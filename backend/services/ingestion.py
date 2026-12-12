"""
Ingestion and metadata projection  pi(D).

Phase 2 keeps the Phase 1 guarantee — the DataFrame never leaves this module
and only statistics are returned — but adds *in-boundary value detectors*.
Each detector looks at raw values while they are still inside the request
scope and retains only a count or a rate, never a value:

  * Luhn-valid PAN rate, masked-PAN rate, magnetic-track pattern rate
  * any-format date rate (ISO and DD/MM/YYYY style), impossible-date count,
    future-date count, max *past* date (fixes the Phase 1 staleness masking)
  * ISO-4217 / ISO-3166 membership rates (not just shape regexes)
  * text length bounds, digits-in-name rate, numeric-stored-as-text rate,
    mean character entropy (tokenisation evidence)
  * dataset-level duplicate-row count, arithmetic reconciliation violations,
    currency/country mismatch count and categorical label inconsistency

Small-n suppression: below ``SMALL_N`` rows, numeric extrema and means are
withheld because for n = 1 they *are* the record.
Strict privacy mode withholds extrema and means for every column; all rules
that need them have count-based fallbacks.
"""
import io
import math
import os
import re
from collections import Counter
from datetime import datetime

import numpy as np
import pandas as pd
from fastapi import HTTPException, UploadFile

from core.vocab import (CONCEPTS, COUNTRY_CURRENCY, ISO_3166_ALPHA2, ISO_4217, SIGNED_ROW_LABELS,
                        is_event_time, matches, matches_concept)

SMALL_N = int(os.environ.get("FINAUDIT_SMALL_N", "10"))
MAX_UPLOAD_MB = float(os.environ.get("FINAUDIT_MAX_UPLOAD_MB", "50"))
DETECTOR_SAMPLE = int(os.environ.get("FINAUDIT_DETECTOR_SAMPLE", "200000"))

SUPPORTED = (".csv", ".json", ".xls", ".xlsx", ".parquet")

# Shape detectors kept from Phase 1 (rates are comparable across versions).
PATTERNS = {
    "email": r"[^@\s]+@[^@\s]+\.[^@\s]+$",
    "phone": r"^\+?1?\d{9,15}$",
    "iso_date": r"^\d{4}-\d{2}-\d{2}",
    "currency_code": r"^[A-Z]{3}$",
    "country_code": r"^[A-Z]{2,3}$",
}
_DMY = r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{4}$"
_YMD_SLASH = r"^\d{4}/\d{1,2}/\d{1,2}$"
_MASKED_PAN = r"^\d{0,6}[Xx*#•]{4,}\d{2,4}$"
_TRACK = r"^%?B\d{12,19}\^|^;\d{12,19}="
_DIGITS_ONLY = re.compile(r"[\s-]")
_LEI = r"^[A-Z0-9]{18}[0-9]{2}$"
_SSN_IN = r"\b\d{3}-\d{2}-\d{4}\b"
_EMAIL_IN = r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}"
_IBAN_IN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
_CARD_IN = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_CARD_IN_RE2 = r"\d(?:[ -]?\d){12,18}"   # vectorised pre-filter (RE2 has no look-around)
BENFORD = [math.log10(1 + 1 / d) for d in range(1, 10)]
BENFORD_MIN_N = 300


async def load_data(file: UploadFile) -> pd.DataFrame:
    """Read an upload into an in-memory DataFrame (never written to disk)."""
    filename = (file.filename or "").lower()
    if not filename.endswith(SUPPORTED):
        raise HTTPException(status_code=400,
                            detail="Unsupported file format. Upload CSV, JSON, Excel or Parquet.")
    content = await file.read()
    limit = int(MAX_UPLOAD_MB * 1024 * 1024)
    if len(content) > limit:
        raise HTTPException(status_code=413,
                            detail=f"File exceeds the {MAX_UPLOAD_MB:g} MB upload limit.")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    try:
        buf = io.BytesIO(content)
        if filename.endswith(".csv"):
            try:
                return pd.read_csv(buf)
            except UnicodeDecodeError:
                return pd.read_csv(io.BytesIO(content), encoding="latin1")
        if filename.endswith(".json"):
            return pd.read_json(buf)
        if filename.endswith((".xls", ".xlsx")):
            return pd.read_excel(buf)
        return pd.read_parquet(buf)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error processing file: {e}")
    finally:
        del content


# ---------------------------------------------------------------------------
# Value-level helpers (operate on raw values, return numbers only)
# ---------------------------------------------------------------------------
def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _pan_mask(values: pd.Series) -> pd.Series:
    """Boolean mask: value is 13-19 digits (spaces/dashes allowed) and passes Luhn."""
    s = values.astype("string[pyarrow]").str.replace(r"[\s-]", "", regex=True)
    cand = s.str.fullmatch(r"\d{13,19}").fillna(False).to_numpy(dtype=bool)
    out = pd.Series(False, index=values.index)
    if cand.any():
        out[cand] = s[cand].astype(object).map(_luhn_ok).to_numpy(dtype=bool)
    return out


def _pan_rate(series: pd.Series) -> int:
    return int(_pan_mask(series).sum())


def _mod97(s: str) -> int:
    """ISO 7064 MOD 97-10 remainder after letters -> digits (A=10 .. Z=35)."""
    digits = "".join(str(int(ch, 36)) for ch in s)
    return int(digits) % 97


def _lei_ok(s: str) -> bool:
    return bool(re.fullmatch(_LEI, s)) and _mod97(s) == 1


def _iban_ok(s: str) -> bool:
    return _mod97(s[4:] + s[:4]) == 1


def _has_iban(text: str) -> bool:
    return any(_iban_ok(m) for m in _IBAN_IN.findall(text.upper()))


def _has_card(text: str) -> bool:
    for m in _CARD_IN.findall(text):
        d = re.sub(r"\D", "", m)
        if 13 <= len(d) <= 19 and _luhn_ok(d):
            return True
    return False


def benford_stats(first_digit_counts: dict) -> dict:
    """Mean absolute deviation of the first-digit distribution from Benford's law."""
    n = int(sum(first_digit_counts.get(d, 0) for d in range(1, 10)))
    if n == 0:
        return {}
    mad = sum(abs(first_digit_counts.get(d, 0) / n - BENFORD[d - 1]) for d in range(1, 10)) / 9
    return {"benford_n": n, "benford_mad": round(mad, 5)}


def _entropy(s: str) -> float:
    if not s:
        return 0.0
    counts = Counter(s)
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _to_dt(values, **kw):
    out = pd.to_datetime(values, errors="coerce", utc=True, **kw)
    return out.dt.tz_convert(None).astype("datetime64[ns]")


def _parse_dates(u: pd.Series):
    """Parse ISO, YYYY/MM/DD and day-first formats over distinct values.

    Returns (parsed, shape_mask, dmy_mask) aligned with ``u``.
    """
    iso_mask = u.str.match(r"^\d{4}-\d{1,2}-\d{1,2}")
    dmy_mask = u.str.match(_DMY)
    ymd_mask = u.str.match(_YMD_SLASH)
    parsed = pd.Series(pd.NaT, index=u.index, dtype="datetime64[ns]")
    if iso_mask.any():
        parsed[iso_mask] = _to_dt(u[iso_mask], format="ISO8601")
    if ymd_mask.any():
        parsed[ymd_mask] = _to_dt(u[ymd_mask], format="%Y/%m/%d")
    if dmy_mask.any():
        parsed[dmy_mask] = _to_dt(u[dmy_mask].str.replace(r"[.-]", "/", regex=True), format="%d/%m/%Y")
    return parsed, (iso_mask | dmy_mask | ymd_mask), dmy_mask


def _naive(ts: pd.Series) -> pd.Series:
    try:
        if getattr(ts.dt, "tz", None) is not None:
            return ts.dt.tz_convert(None)
    except (AttributeError, TypeError):
        pass
    return ts


def _date_stats(parsed: pd.Series, n_shape: int, now: pd.Timestamp, weights=None) -> dict:
    """Date statistics; ``weights`` gives the row count behind each parsed value."""
    w = pd.Series(1, index=parsed.index) if weights is None else pd.Series(weights, index=parsed.index)
    ok = parsed.notna()
    valid = _naive(parsed[ok])
    w = w[ok]
    out = {"impossible_date_count": int(n_shape - w.sum())}
    if valid.empty:
        return out
    past = valid[valid <= now]
    out.update({
        "min_date": valid.min().isoformat(),
        "max_date": valid.max().isoformat(),
        "future_date_count": int(w[valid > now].sum()),
        "pre_1900_count": int(w[valid < pd.Timestamp("1900-01-01")].sum()),
    })
    if not past.empty:
        out["max_past_date"] = past.max().isoformat()
    return out


def _profile_numeric(col: str, series: pd.Series, n: int, strict: bool) -> dict:
    stats = {}
    clean = series.dropna()
    if clean.empty:
        return stats
    stats["negative_count"] = int((clean < 0).sum())
    stats["zero_count"] = int((clean == 0).sum())
    is_int = pd.api.types.is_integer_dtype(clean) or bool((clean % 1 == 0).all())
    stats["fractional_percentage"] = 0.0 if is_int else float(round((clean % 1 != 0).mean() * 100, 2))
    if not strict and n >= SMALL_N:
        stats.update({"min": float(clean.min()), "max": float(clean.max()),
                      "mean": float(clean.mean())})
    else:
        stats["extrema_suppressed"] = True
    nz = clean[clean != 0].abs().astype(float)
    if len(nz) >= BENFORD_MIN_N:
        v = nz.to_numpy()
        fd = pd.Series((v / np.power(10.0, np.floor(np.log10(v)))).astype(int)).clip(1, 9)
        stats.update(benford_stats(fd.value_counts().to_dict()))
    # A PAN stored as an integer column is still a PAN.
    if is_int and clean.abs().max() >= 1e12:
        sample = clean.astype("int64").astype(str).head(DETECTOR_SAMPLE)
        stats["pan_luhn_match_percentage"] = round(_pan_rate(sample) / len(sample) * 100, 2)
    return stats


def _profile_text(col: str, series: pd.Series, n: int, now: pd.Timestamp,
                  population_nonnull: int | None = None, reference: dict | None = None) -> dict:
    """Value detectors run once per *distinct* value and are weighted by frequency.

    ``series`` may be the full column or a sample of it; ``population_nonnull``
    gives the column's true non-null count so counts are extrapolated correctly.
    """
    stats = {}
    clean = series.dropna().astype(str).str.strip()
    clean = clean[clean != ""]
    if clean.empty:
        return stats
    sample = clean.head(DETECTOR_SAMPLE)
    pop = population_nonnull if population_nonnull else len(clean)
    k = len(sample) / max(pop, 1)  # extrapolation factor for sampled detectors
    vc = sample.value_counts(sort=False)
    # Arrow-backed strings: pandas runs str.match/contains/fullmatch in pyarrow's vectorised RE2 engine
    u = pd.Series(vc.index.astype(str), dtype="string[pyarrow]")
    w = vc.to_numpy()
    total = float(w.sum())
    denom = max(n, 1)

    def weighted(mask) -> float:
        return float((pd.Series(mask).fillna(False).to_numpy(dtype=bool) * w).sum())

    def pct(mask) -> float:
        return round(weighted(mask) / total * 100, 2)

    for pat_name, pat in PATTERNS.items():
        c = int(weighted(u.str.match(pat)) / k)
        stats[f"{pat_name}_match_count"] = c
        stats[f"{pat_name}_match_percentage"] = float(round(c / denom * 100, 2))

    upper = u.str.upper()
    stats["iso4217_valid_percentage"] = pct(upper.isin(ISO_4217))
    stats["iso3166_valid_percentage"] = pct(upper.isin(ISO_3166_ALPHA2))

    parsed, shape_mask, dmy_mask = _parse_dates(u)
    shape = weighted(shape_mask)
    stats["date_like_match_percentage"] = round(shape / total * 100, 2)
    stats["non_iso_date_percentage"] = pct(dmy_mask)
    if shape / total > 0.5:
        sel = shape_mask.to_numpy()
        ds = _date_stats(parsed[sel], shape, now, weights=w[sel])
        for key in ("impossible_date_count", "future_date_count", "pre_1900_count"):
            if key in ds:
                ds[key] = int(ds[key] / k)
        stats.update(ds)

    stats["pan_luhn_match_percentage"] = pct(_pan_mask(u))
    stats["masked_pan_match_percentage"] = pct(u.str.match(_MASKED_PAN))
    stats["track_data_match_percentage"] = pct(u.str.match(_TRACK))
    stats["cvv_shape_percentage"] = pct(u.str.fullmatch(r"\d{3,4}"))

    # LEI (ISO 17442): 20 characters, ISO 7064 MOD 97-10 check digits (checksum only on shape matches)
    lei_shape = u.str.fullmatch(_LEI).fillna(False)
    stats["lei_shape_percentage"] = pct(lei_shape)
    if lei_shape.any():
        lei_ok = pd.Series(False, index=u.index)
        lei_ok[lei_shape.to_numpy(dtype=bool)] = u[lei_shape].astype(object).map(_lei_ok).to_numpy(dtype=bool)
        stats["lei_valid_percentage"] = pct(lei_ok)

    # PII hidden inside free text (counted, never kept); vectorised pre-filters keep this cheap
    ws = u.str.contains(r"\s", regex=True)
    stats["whitespace_percentage"] = pct(ws)
    ssn = u.str.contains(_SSN_IN, regex=True)
    email_in = ws & u.str.contains(_EMAIL_IN, regex=True)   # a bare e-mail column is not "free text"
    iban = pd.Series(False, index=u.index)
    cand = u.str.contains(_IBAN_IN.pattern, regex=True)
    if cand.any():
        iban[cand.fillna(False).to_numpy(dtype=bool)] = u[cand].astype(object).map(_has_iban).to_numpy(dtype=bool)
    card = pd.Series(False, index=u.index)
    cand = ws & u.str.contains(_CARD_IN_RE2, regex=True)   # card numbers *inside* text
    if cand.any():
        card[cand.fillna(False).to_numpy(dtype=bool)] = u[cand].astype(object).map(_has_card).to_numpy(dtype=bool)
    stats["freetext_ssn_percentage"] = pct(ssn)
    stats["freetext_iban_percentage"] = pct(iban)
    stats["freetext_email_percentage"] = pct(email_in)
    stats["freetext_card_percentage"] = pct(card)
    stats["freetext_pii_percentage"] = pct(ssn | email_in | iban | card)

    if reference and reference.get("currencies"):
        stats["iso4217_active_percentage"] = pct(upper.isin(reference["currencies"]))

    lengths = u.str.len().to_numpy(dtype=float)
    stats["max_length"] = int(lengths.max())
    stats["mean_length"] = round(float((lengths * w).sum() / total), 2)
    stats["contains_digit_percentage"] = pct(u.str.contains(r"\d"))
    stats["numeric_text_percentage"] = pct(pd.to_numeric(u.str.replace(",", "", regex=False),
                                                         errors="coerce").notna())
    ent = u.head(2000).astype(object)
    stats["mean_entropy"] = round(float((ent.map(_entropy).to_numpy(dtype=float) * w[:len(ent)]).sum()
                                        / max(w[:len(ent)].sum(), 1)), 3)

    if len(u) <= 50:
        folded = Counter(str(v).lower() for v in u)
        stats["label_variant_count"] = int(sum(c - 1 for c in folded.values() if c > 1))
    return stats


def _dataset_checks(df: pd.DataFrame) -> dict:
    """Row-level invariants evaluated inside the boundary; counts only."""
    out = {}
    try:
        out["duplicate_row_count"] = int(df.duplicated().sum())
    except TypeError:  # unhashable cells (nested JSON)
        out["duplicate_row_count"] = int(df.astype(str).duplicated().sum())

    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    totals = [c for c in numeric if matches(c, CONCEPTS["total"])]
    comps = [c for c in numeric if matches(c, CONCEPTS["component"]) and c not in totals]
    checks = []
    for t in totals:
        if not comps:
            break
        sign = pd.Series(1.0, index=comps)
        for c in comps:
            if matches(c, {"discount"}):
                sign[c] = -1.0
        recon = sum(df[c].fillna(0) * sign[c] for c in comps)
        tol = df[t].abs().fillna(0) * 0.005 + 0.01
        mask = df[t].notna()
        violations = int(((df[t] - recon).abs() > tol)[mask].sum())
        checks.append({"target": t, "components": comps, "rows_checked": int(mask.sum()),
                       "violations": violations})
    out["arithmetic_checks"] = checks

    cur = [c for c in df.columns if matches(c, CONCEPTS["currency"]) and df[c].dtype == object]
    cty = [c for c in df.columns if matches(c, CONCEPTS["country"]) and df[c].dtype == object
           and not matches(c, {"national id", "nationality"})]
    if cur and cty:
        a = df[cur[0]].astype(str).str.upper()
        b = df[cty[0]].astype(str).str.upper()
        expected = b.map(COUNTRY_CURRENCY)
        checkable = expected.notna()
        out["currency_country_check"] = {
            "currency_column": cur[0], "country_column": cty[0],
            "rows_checked": int(checkable.sum()),
            "mismatches": int((a[checkable] != expected[checkable]).sum()),
        }

    # Negative amounts that a row-type column does NOT explain (refund, credit, reversal ...)
    types = [c for c in df.columns if matches_concept(c, "txn_type")
             and (not pd.api.types.is_numeric_dtype(df[c]) or pd.api.types.is_bool_dtype(df[c]))]
    # prefer the column whose labels actually include refund/credit-style values
    types.sort(key=lambda c: -df[c].astype(str).str.strip().str.lower().isin(SIGNED_ROW_LABELS).mean())
    if types:
        label = df[types[0]].astype(str).str.strip().str.lower()
        explained = label.isin(SIGNED_ROW_LABELS)
        unexplained = {}
        for c in numeric:
            if not pd.api.types.is_bool_dtype(df[c]):
                unexplained[c] = int(((df[c] < 0) & ~explained).sum())
        out["negative_context"] = {"type_column": types[0], "unexplained_negatives": unexplained}

    # Volume per currency for FX normalisation (groups below SMALL_N rows are pooled)
    amt = [c for c in numeric if matches_concept(c, "total")] or \
          [c for c in numeric if matches_concept(c, "amount")]
    if cur and amt:
        g = df.groupby(df[cur[0]].astype(str).str.upper())[amt[0]].agg(["sum", "count"])
        big = g[g["count"] >= SMALL_N]
        out["amount_by_currency"] = {
            "amount_column": amt[0], "currency_column": cur[0],
            "totals": {k: round(float(v), 2) for k, v in big["sum"].items()},
            "pooled_small_groups": int((g["count"] < SMALL_N).sum()),
        }
    return out


def profile_dataset(df: pd.DataFrame, privacy_mode: str = "standard", engine: str | None = None,
                    reference: dict | None = None) -> dict:
    """Return pi(D).

    ``auto`` (default): in-memory frames up to the detector sample size use the pandas
    engine (exhaustive and fastest there); larger ones use DuckDB (exact SQL aggregates
    over every row + a seeded reservoir sample for the Python detectors). Both engines
    produce identical verdicts on the benchmark corpus. Files, object storage and
    databases are always profiled by DuckDB (services.connectors).
    """
    engine = (engine or os.environ.get("FINAUDIT_PROFILER", "auto")).lower()
    if engine == "auto":
        engine = "pandas" if len(df) <= DETECTOR_SAMPLE else "duckdb"
    if engine == "duckdb":
        from services.profiler_sql import profile_dataframe
        return profile_dataframe(df, privacy_mode=privacy_mode, reference=reference)
    return profile_dataset_pandas(df, privacy_mode, reference)


def profile_dataset_pandas(df: pd.DataFrame, privacy_mode: str = "standard",
                           reference: dict | None = None) -> dict:
    """Reference implementation of pi(D): statistics only, no cell value is copied out."""
    strict = str(privacy_mode).lower() == "strict"
    n = len(df)
    now = pd.Timestamp(datetime.now())
    profile = {
        "total_rows": n,
        "total_columns": len(df.columns),
        "profile_version": 3,
        "engine": "pandas",
        "privacy_mode": "strict" if strict else "standard",
        "small_n_suppressed": n < SMALL_N,
        "columns": {},
    }
    for col in df.columns:
        s = df[col]
        name = str(col)
        stats = {
            "dtype": str(s.dtype),
            "null_count": int(s.isnull().sum()),
            "null_percentage": float(round(s.isnull().mean() * 100, 2)) if n else 0.0,
            "unique_count": int(s.nunique()),
            "is_numeric": bool(pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)),
            "event_time": is_event_time(name),
        }
        if stats["is_numeric"]:
            stats.update(_profile_numeric(name, s, n, strict))
        elif pd.api.types.is_datetime64_any_dtype(s):
            valid = _naive(s.dropna())
            stats["date_like_match_percentage"] = round(len(valid) / max(n, 1) * 100, 2)
            stats["iso_date_match_percentage"] = stats["date_like_match_percentage"]
            stats.update(_date_stats(valid, len(valid), now))
        else:
            stats.update(_profile_text(name, s, n, now, reference=reference))
        profile["columns"][name] = stats
    profile["dataset_checks"] = _dataset_checks(df)
    if reference:
        profile["reference"] = reference_summary(reference)
    return profile


def reference_summary(reference: dict) -> dict:
    """What external reference data was used (never any user value)."""
    return {k: v for k, v in reference.items() if k != "currencies"} | {
        "currency_count": len(reference.get("currencies") or [])}
