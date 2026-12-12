"""
DuckDB profiling engine — produces the same projection pi(D) as the pandas
reference implementation, but streams the data:

* exact column statistics (nulls, distinct counts, extrema, negatives, zeros,
  fractional share, Benford first-digit counts, max length, date ranges,
  label variants) and dataset invariants (duplicate rows, arithmetic
  reconciliation, currency/country consistency, unexplained negatives,
  volume per currency) are computed as SQL aggregates over the *whole*
  relation in constant memory;
* value detectors that need Python (Luhn, ISO 7064 for LEI/IBAN, free-text
  PII, entropy) run on a fixed-seed reservoir sample and are extrapolated.

``strict`` push-down mode skips the sample entirely: only SQL aggregates and
SQL-expressible regex rates are computed, so no row ever leaves the engine.
The relation can be a registered DataFrame, a file (CSV/Parquet/JSON, local or
s3://, gs://, https://) or an attached database table (see services.connectors).
"""
import math
import re
from datetime import datetime

import duckdb
import pandas as pd

from core.vocab import (CONCEPTS, COUNTRY_CURRENCY, ISO_3166_ALPHA2, ISO_4217, SIGNED_ROW_LABELS,
                        is_event_time, matches, matches_concept)
from services.ingestion import (BENFORD_MIN_N, DETECTOR_SAMPLE, PATTERNS, SMALL_N, _DMY, _YMD_SLASH,
                                _pan_mask, _profile_text, benford_stats, reference_summary)

_INT = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER",
        "UBIGINT", "UHUGEINT", "INT")
_FLOAT = ("FLOAT", "DOUBLE", "REAL", "DECIMAL")


def q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _lit(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _family(dtype: str) -> str:
    t = dtype.upper()
    if t.startswith("BOOL"):
        return "bool"
    if t.startswith(_INT):
        return "int"
    if t.startswith(_FLOAT):
        return "float"
    if t.startswith(("DATE", "TIMESTAMP")):
        return "datetime"
    return "text"


_PANDAS_DTYPE = {"bool": "bool", "int": "int64", "float": "float64", "datetime": "datetime64[ns]", "text": "object"}


def _connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    return con


def profile_dataframe(df: pd.DataFrame, privacy_mode: str = "standard", reference: dict | None = None,
                      detector_sample: int = DETECTOR_SAMPLE) -> dict:
    """Profile an in-memory upload with DuckDB (zero-copy scan of the DataFrame)."""
    con = _connect()
    try:
        # NaN in float columns is "missing" in pandas; make it NULL for SQL
        con.register("upload_df", df)
        return profile_relation(con, "upload_df", privacy_mode=privacy_mode, reference=reference,
                                detector_sample=detector_sample, order=list(map(str, df.columns)))
    finally:
        con.close()


def profile_relation(con, relation: str, privacy_mode: str = "standard", reference: dict | None = None,
                     detector_sample: int = DETECTOR_SAMPLE, strict_pushdown: bool = False,
                     order: list | None = None) -> dict:
    strict = str(privacy_mode).lower() == "strict"
    now = datetime.now().replace(microsecond=0)
    desc = con.execute(f"DESCRIBE SELECT * FROM {relation}").fetchall()
    cols = [(str(r[0]), _family(str(r[1]))) for r in desc]
    if order:
        pos = {c: i for i, c in enumerate(order)}
        cols.sort(key=lambda c: pos.get(c[0], 1e9))
    n = int(con.execute(f"SELECT count(*) FROM {relation}").fetchone()[0])

    def expr(c, fam):
        return f"NULLIF({q(c)}, 'NaN'::DOUBLE)" if fam == "float" else q(c)

    # ---- one pass of exact column aggregates --------------------------------
    sel, keys = [], []
    for c, fam in cols:
        e = expr(c, fam)
        sel += [f"count({e})", f"count(DISTINCT {e})"]
        keys += [(c, "nn"), (c, "uniq")]
        if fam in ("int", "float"):
            sel += [f"min({e})", f"max({e})", f"avg({e})", f"sum(CASE WHEN {e} < 0 THEN 1 ELSE 0 END)",
                    f"sum(CASE WHEN {e} = 0 THEN 1 ELSE 0 END)",
                    f"sum(CASE WHEN {e} <> floor({e}) THEN 1 ELSE 0 END)", f"max(abs({e}))",
                    f"sum(CASE WHEN {e} <> 0 THEN 1 ELSE 0 END)"]
            keys += [(c, k) for k in ("min", "max", "mean", "neg", "zero", "frac", "absmax", "nonzero")]
        elif fam == "text":
            t = f"trim(CAST({q(c)} AS VARCHAR))"
            sel += [f"max(length({t}))", f"count(DISTINCT CASE WHEN {t} <> '' THEN {t} END)"]
            keys += [(c, "maxlen"), (c, "distinct_nonempty")]
        elif fam == "datetime":
            ts = f"CAST({q(c)} AS TIMESTAMP)"
            sel += [f"min({ts})", f"max({ts})", f"max({ts}) FILTER (WHERE {ts} <= {_lit(now)}::TIMESTAMP)",
                    f"count(*) FILTER (WHERE {ts} > {_lit(now)}::TIMESTAMP)",
                    f"count(*) FILTER (WHERE {ts} < TIMESTAMP '1900-01-01')"]
            keys += [(c, k) for k in ("dmin", "dmax", "dpast", "dfuture", "dpre1900")]
    agg = {}
    if sel:
        row = con.execute(f"SELECT {', '.join(sel)} FROM {relation}").fetchone()
        agg = {k: v for k, v in zip(keys, row)}

    # ---- reservoir sample for Python detectors -------------------------------
    sample_cols = [c for c, fam in cols if fam == "text"]
    sample_cols += [c for c, fam in cols if fam == "int" and (agg.get((c, "absmax")) or 0) >= 1e12]
    sample = None
    if sample_cols and not strict_pushdown and detector_sample > 0 and n:
        sql = (f"SELECT {', '.join(q(c) for c in sample_cols)} FROM {relation} "
               f"USING SAMPLE reservoir({int(detector_sample)} ROWS) REPEATABLE (42)") if n > detector_sample \
            else f"SELECT {', '.join(q(c) for c in sample_cols)} FROM {relation}"
        sample = con.execute(sql).df()

    profile = {
        "total_rows": n, "total_columns": len(cols), "profile_version": 3, "engine": "duckdb",
        "privacy_mode": "strict" if strict else "standard", "small_n_suppressed": n < SMALL_N,
        "detector_mode": "strict-pushdown" if strict_pushdown else
        ("sampled" if n > detector_sample else "exhaustive"),
        "columns": {},
    }
    for c, fam in cols:
        nn = int(agg.get((c, "nn")) or 0)
        st = {
            "dtype": _PANDAS_DTYPE[fam],
            "null_count": n - nn,
            "null_percentage": float(round((n - nn) / n * 100, 2)) if n else 0.0,
            "unique_count": int(agg.get((c, "uniq")) or 0),
            "is_numeric": fam in ("int", "float"),
            "event_time": is_event_time(c),
        }
        if fam in ("int", "float") and nn:
            st["negative_count"] = int(agg[(c, "neg")] or 0)
            st["zero_count"] = int(agg[(c, "zero")] or 0)
            frac = int(agg[(c, "frac")] or 0)
            st["fractional_percentage"] = 0.0 if (fam == "int" or frac == 0) else float(round(frac / nn * 100, 2))
            if not strict and n >= SMALL_N:
                st.update({"min": float(agg[(c, "min")]), "max": float(agg[(c, "max")]),
                           "mean": float(agg[(c, "mean")])})
            else:
                st["extrema_suppressed"] = True
            if int(agg[(c, "nonzero")] or 0) >= BENFORD_MIN_N:
                st.update(_benford_sql(con, relation, expr(c, fam)))
            if sample is not None and c in sample.columns:
                vals = sample[c].dropna().astype("int64").astype(str)
                if len(vals):
                    st["pan_luhn_match_percentage"] = round(_pan_mask(vals).sum() / len(vals) * 100, 2)
        elif fam == "datetime" and nn:
            st["date_like_match_percentage"] = round(nn / max(n, 1) * 100, 2)
            st["iso_date_match_percentage"] = st["date_like_match_percentage"]
            st["impossible_date_count"] = 0
            st["min_date"] = agg[(c, "dmin")].isoformat()
            st["max_date"] = agg[(c, "dmax")].isoformat()
            st["future_date_count"] = int(agg[(c, "dfuture")] or 0)
            st["pre_1900_count"] = int(agg[(c, "dpre1900")] or 0)
            if agg[(c, "dpast")] is not None:
                st["max_past_date"] = agg[(c, "dpast")].isoformat()
        elif fam in ("text", "bool") and nn:
            if fam == "text" and sample is not None:
                st.update(_profile_text(c, sample[c], n, pd.Timestamp(now), population_nonnull=nn,
                                        reference=reference))
            elif fam == "text":
                st.update(_sql_text_rates(con, relation, c, n, reference))
            if fam == "text":
                st["max_length"] = int(agg.get((c, "maxlen")) or 0)
        profile["columns"][c] = st
    _exact_text_batched(con, relation, [c for c, fam in cols if fam == "text"], profile["columns"], agg, now)
    profile["dataset_checks"] = _dataset_checks_sql(con, relation, cols, n)
    if reference:
        profile["reference"] = reference_summary(reference)
    return profile


# ---------------------------------------------------------------------------
def _benford_sql(con, relation, e) -> dict:
    rows = con.execute(
        f"SELECT LEAST(GREATEST(CAST(floor(abs({e}) / pow(10, floor(log10(abs({e}))))) AS INTEGER), 1), 9) d, "
        f"count(*) FROM {relation} WHERE {e} IS NOT NULL AND {e} <> 0 GROUP BY d").fetchall()
    return benford_stats({int(d): int(k) for d, k in rows})


def _date_expr(t: str) -> tuple:
    iso = f"regexp_matches({t}, '^\\d{{4}}-\\d{{1,2}}-\\d{{1,2}}')"
    dmy = f"regexp_full_match({t}, {_lit(_DMY[1:-1])})"
    ymd = f"regexp_full_match({t}, {_lit(_YMD_SLASH[1:-1])})"
    parsed = (f"CASE WHEN {iso} THEN CAST(try_cast({t} AS TIMESTAMPTZ) AS TIMESTAMP) "
              f"WHEN {ymd} THEN try_strptime({t}, '%Y/%m/%d') "
              f"WHEN {dmy} THEN try_strptime(replace(replace({t}, '.', '/'), '-', '/'), '%d/%m/%Y') END")
    return f"({iso} OR {dmy} OR {ymd})", parsed


def _exact_text_batched(con, relation, text_cols, stats, agg, now):
    """Exact whole-relation label variants and date ranges, in at most two scans for all columns."""
    low = [c for c in text_cols if (agg.get((c, "distinct_nonempty")) or 0) <= 50 and stats[c].get("null_count", 0)
           < stats[c].get("null_count", 0) + 1]
    low = [c for c in low if c in stats]
    if low:
        exprs = [f"list(DISTINCT trim(CAST({q(c)} AS VARCHAR))) FILTER (WHERE {q(c)} IS NOT NULL AND "
                 f"trim(CAST({q(c)} AS VARCHAR)) <> '')" for c in low]
        row = con.execute(f"SELECT {', '.join(exprs)} FROM {relation}").fetchone()
        for c, vals in zip(low, row):
            folded = {}
            for v in vals or []:
                folded[v.lower()] = folded.get(v.lower(), 0) + 1
            stats[c]["label_variant_count"] = int(sum(k - 1 for k in folded.values() if k > 1))
    for c in text_cols:
        if c not in low:
            stats[c].pop("label_variant_count", None)

    dated = [c for c in text_cols if stats[c].get("date_like_match_percentage", 0) > 50]
    if not dated:
        return
    nowl = f"{_lit(now)}::TIMESTAMP"
    inner, outer = [], []
    for i, c in enumerate(dated):
        t = f"trim(CAST({q(c)} AS VARCHAR))"
        shape, parsed = _date_expr(t)
        nonempty = f"{q(c)} IS NOT NULL AND {t} <> ''"
        inner += [f"({nonempty} AND {shape}) AS s{i}", f"CASE WHEN {nonempty} THEN {parsed} END AS d{i}"]
        outer += [f"count(*) FILTER (WHERE s{i})", f"count(d{i})", f"min(d{i})", f"max(d{i})",
                  f"max(d{i}) FILTER (WHERE d{i} <= {nowl})", f"count(*) FILTER (WHERE d{i} > {nowl})",
                  f"count(*) FILTER (WHERE d{i} < TIMESTAMP '1900-01-01')"]
    row = con.execute(f"SELECT {', '.join(outer)} FROM (SELECT {', '.join(inner)} FROM {relation})").fetchone()
    for i, c in enumerate(dated):
        n_shape, n_valid, dmin, dmax, dpast, dfut, dpre = row[i * 7:(i + 1) * 7]
        st = stats[c]
        st["impossible_date_count"] = int(n_shape - n_valid)
        for key in ("min_date", "max_date", "max_past_date", "future_date_count", "pre_1900_count"):
            st.pop(key, None)
        if n_valid:
            st.update({"min_date": dmin.isoformat(), "max_date": dmax.isoformat(),
                       "future_date_count": int(dfut), "pre_1900_count": int(dpre)})
            if dpast is not None:
                st["max_past_date"] = dpast.isoformat()


def _sql_text_rates(con, relation, c, n, reference) -> dict:
    """Strict push-down: regex/list rates computed entirely in SQL (no rows leave the engine)."""
    t = f"trim(CAST({q(c)} AS VARCHAR))"
    shape, _ = _date_expr(t)
    parts = {f"{k}_match_count": f"count(*) FILTER (WHERE regexp_matches({t}, {_lit(v)}))" for k, v in PATTERNS.items()}
    iso_list = ", ".join(_lit(x) for x in sorted(ISO_4217))
    cty_list = ", ".join(_lit(x) for x in sorted(ISO_3166_ALPHA2))
    parts.update({
        "_nn": "count(*)",
        "_date": f"count(*) FILTER (WHERE {shape})",
        "_dmy": f"count(*) FILTER (WHERE regexp_full_match({t}, {_lit(_DMY[1:-1])}))",
        "_iso4217": f"count(*) FILTER (WHERE upper({t}) IN ({iso_list}))",
        "_iso3166": f"count(*) FILTER (WHERE upper({t}) IN ({cty_list}))",
        "_digit": f"count(*) FILTER (WHERE regexp_matches({t}, '\\d'))",
        "_numeric": f"count(*) FILTER (WHERE try_cast(replace({t}, ',', '') AS DOUBLE) IS NOT NULL)",
        "_ws": f"count(*) FILTER (WHERE regexp_matches({t}, '\\s'))",
        "_meanlen": f"avg(length({t}))",
    })
    keys = list(parts)
    row = con.execute(f"SELECT {', '.join(parts[k] for k in keys)} FROM {relation} "
                      f"WHERE {q(c)} IS NOT NULL AND {t} <> ''").fetchone()
    r = dict(zip(keys, row))
    nn = max(int(r["_nn"]), 1)
    out = {}
    for k in PATTERNS:
        cnt = int(r[f"{k}_match_count"])
        out[f"{k}_match_count"] = cnt
        out[f"{k}_match_percentage"] = round(cnt / max(n, 1) * 100, 2)
    out.update({
        "date_like_match_percentage": round(r["_date"] / nn * 100, 2),
        "non_iso_date_percentage": round(r["_dmy"] / nn * 100, 2),
        "iso4217_valid_percentage": round(r["_iso4217"] / nn * 100, 2),
        "iso3166_valid_percentage": round(r["_iso3166"] / nn * 100, 2),
        "contains_digit_percentage": round(r["_digit"] / nn * 100, 2),
        "numeric_text_percentage": round(r["_numeric"] / nn * 100, 2),
        "whitespace_percentage": round(r["_ws"] / nn * 100, 2),
        "mean_length": round(float(r["_meanlen"] or 0), 2),
    })
    return out


def _dataset_checks_sql(con, relation, cols, n) -> dict:
    out = {}
    all_cols = ", ".join(q(c) for c, _ in cols)
    if cols:
        distinct = con.execute(f"SELECT count(*) FROM (SELECT DISTINCT {all_cols} FROM {relation})").fetchone()[0]
        out["duplicate_row_count"] = int(n - distinct)
    numeric = [c for c, fam in cols if fam in ("int", "float")]
    fam_of = dict(cols)

    def num(c):
        return f"NULLIF({q(c)}, 'NaN'::DOUBLE)" if fam_of[c] == "float" else q(c)

    totals = [c for c in numeric if matches(c, CONCEPTS["total"])]
    comps = [c for c in numeric if matches(c, CONCEPTS["component"]) and c not in totals]
    checks = []
    for t in totals:
        if not comps:
            break
        recon = " + ".join(f"{'-' if matches(c, {'discount'}) else ''}coalesce({num(c)}, 0)" for c in comps)
        r = con.execute(f"SELECT count({num(t)}), count(*) FILTER (WHERE {num(t)} IS NOT NULL AND "
                        f"abs({num(t)} - ({recon})) > abs({num(t)}) * 0.005 + 0.01) FROM {relation}").fetchone()
        checks.append({"target": t, "components": comps, "rows_checked": int(r[0]), "violations": int(r[1])})
    out["arithmetic_checks"] = checks

    text = [c for c, fam in cols if fam == "text"]
    cur = [c for c in text if matches(c, CONCEPTS["currency"])]
    cty = [c for c in text if matches(c, CONCEPTS["country"]) and not matches(c, {"national id", "nationality"})]
    if cur and cty:
        values = ", ".join(f"({_lit(k)}, {_lit(v)})" for k, v in COUNTRY_CURRENCY.items())
        r = con.execute(
            f"SELECT count(m.ccy), count(*) FILTER (WHERE m.ccy IS NOT NULL AND "
            f"coalesce(upper(CAST(r.{q(cur[0])} AS VARCHAR)), 'NAN') <> m.ccy) "
            f"FROM {relation} r LEFT JOIN (VALUES {values}) m(cc, ccy) "
            f"ON upper(CAST(r.{q(cty[0])} AS VARCHAR)) = m.cc").fetchone()
        out["currency_country_check"] = {"currency_column": cur[0], "country_column": cty[0],
                                         "rows_checked": int(r[0]), "mismatches": int(r[1])}

    labels = ", ".join(_lit(x) for x in sorted(SIGNED_ROW_LABELS))
    types = [c for c, fam in cols if matches_concept(c, "txn_type") and fam in ("text", "bool")]
    if types:
        share = {c: con.execute(
            f"SELECT avg(CASE WHEN lower(trim(CAST({q(c)} AS VARCHAR))) IN ({labels}) THEN 1 ELSE 0 END) "
            f"FROM {relation}").fetchone()[0] or 0 for c in types}
        types.sort(key=lambda c: -share[c])
        tcol = types[0]
        explained = f"coalesce(lower(trim(CAST({q(tcol)} AS VARCHAR))) IN ({labels}), false)"
        unexplained = {}
        for c in numeric:
            unexplained[c] = int(con.execute(
                f"SELECT count(*) FROM {relation} WHERE {num(c)} < 0 AND NOT {explained}").fetchone()[0])
        out["negative_context"] = {"type_column": tcol, "unexplained_negatives": unexplained}

    amt = [c for c in numeric if matches_concept(c, "total")] or [c for c in numeric if matches_concept(c, "amount")]
    if cur and amt:
        rows = con.execute(
            f"SELECT coalesce(upper(CAST({q(cur[0])} AS VARCHAR)), 'NAN') k, sum({num(amt[0])}), count({num(amt[0])}) "
            f"FROM {relation} GROUP BY k").fetchall()
        out["amount_by_currency"] = {
            "amount_column": amt[0], "currency_column": cur[0],
            "totals": {k: round(float(s or 0), 2) for k, s, cnt in rows if cnt >= SMALL_N},
            "pooled_small_groups": int(sum(1 for _, _, cnt in rows if cnt < SMALL_N)),
        }
    return out


def safe_float(v):
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


_ = re  # kept for callers that import the module's regex helpers
