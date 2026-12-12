"""
Data-source connectors for the CLI / CI gate. Data is profiled where it lives:

* local files and globs (CSV/TSV, Parquet, JSON/NDJSON, Excel) - DuckDB
* object storage and HTTP: s3://, gs://, gcs://, https:// - DuckDB httpfs
  (credentials from the usual AWS/GCP environment / credential chain)
* PostgreSQL, MySQL, SQLite - attached read-only through DuckDB scanner
  extensions (``--table schema.table``)
* any other SQLAlchemy URL (Snowflake, BigQuery, SQL Server, ...) - strict
  push-down: only portable aggregates (COUNT, COUNT DISTINCT, MIN/MAX/AVG,
  sign counts, max length, duplicate rows) run *inside the warehouse*; no row
  is transferred, and detector-dependent rules report "not assessable"

Every path returns the same projection pi(D) the web upload produces.
"""
import os
import re
from pathlib import Path

from services.profiler_sql import _connect, profile_relation, q

FILE_READERS = {".csv": "read_csv_auto", ".tsv": "read_csv_auto", ".txt": "read_csv_auto",
                ".parquet": "read_parquet", ".pq": "read_parquet",
                ".json": "read_json_auto", ".jsonl": "read_json_auto", ".ndjson": "read_json_auto"}
DUCK_DB_SCHEMES = {"postgres": "postgres", "postgresql": "postgres", "mysql": "mysql", "sqlite": "sqlite"}


def _lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def _reader_for(path: str) -> str:
    suffix = Path(re.sub(r"[?#].*$", "", path.rstrip("/*"))).suffix.lower()
    if path.endswith("*") or "*" in Path(path).name:
        suffix = Path(path.replace("*", "x")).suffix.lower()
    return FILE_READERS.get(suffix, "read_csv_auto")


def scheme_of(source: str) -> str:
    m = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*)://", source)
    return m.group(1).lower().split("+")[0] if m else "file"


def profile_source(source: str, table: str | None = None, privacy_mode: str = "standard",
                   strict_pushdown: bool = False, reference: dict | None = None) -> dict:
    scheme = scheme_of(source)
    if scheme in ("file", "s3", "gs", "gcs", "http", "https", "az", "azure", "abfss") or os.path.exists(source):
        return _profile_file(source, scheme, privacy_mode, strict_pushdown, reference)
    if scheme in DUCK_DB_SCHEMES:
        return _profile_attached(source, scheme, table, privacy_mode, strict_pushdown, reference)
    return profile_sqlalchemy(source, table, privacy_mode)


def _profile_file(source, scheme, privacy_mode, strict_pushdown, reference):
    con = _connect()
    try:
        if scheme not in ("file",):
            con.execute("INSTALL httpfs; LOAD httpfs;")
            if scheme == "s3":
                con.execute("CREATE OR REPLACE SECRET finaudit_s3 (TYPE s3, PROVIDER credential_chain)")
            elif scheme in ("gs", "gcs"):
                con.execute("CREATE OR REPLACE SECRET finaudit_gcs (TYPE gcs, PROVIDER credential_chain)")
        suffix = Path(source).suffix.lower()
        if suffix in (".xlsx", ".xls"):
            import pandas as pd
            con.register("excel_src", pd.read_excel(source))
            rel = "excel_src"
        else:
            reader = _reader_for(source)
            # audit dirty data: detect types over the whole file so a mixed column stays text
            # and never auto-convert dates: they stay text and go through the date-validity detectors
            opts = {"read_csv_auto": ", sample_size=-1, auto_type_candidates=['BOOLEAN','BIGINT','DOUBLE','VARCHAR']",
                    "read_json_auto": ", sample_size=-1, dateformat='disabled', timestampformat='disabled'"}.get(reader, "")
            rel = f"{reader}({_lit(source)}{opts})"
        prof = profile_relation(con, rel, privacy_mode=privacy_mode, reference=reference,
                                strict_pushdown=strict_pushdown)
        prof["source"] = {"kind": "file" if scheme == "file" else scheme, "pushdown": strict_pushdown}
        return prof
    finally:
        con.close()


def _profile_attached(source, scheme, table, privacy_mode, strict_pushdown, reference):
    if not table and scheme != "sqlite":
        raise ValueError("--table schema.table is required for database sources")
    ext = DUCK_DB_SCHEMES[scheme]
    con = _connect()
    try:
        con.execute(f"INSTALL {ext}; LOAD {ext};")
        if scheme == "sqlite":
            target = source[len("sqlite:///"):] if source.startswith("sqlite:///") else source.split("://", 1)[1]
        else:
            target = source
        con.execute(f"ATTACH {_lit(target)} AS src (TYPE {ext}, READ_ONLY)")
        if not table:
            table = con.execute("SELECT table_name FROM information_schema.tables WHERE table_catalog='src' "
                                "LIMIT 1").fetchone()[0]
        rel = "src." + ".".join(q(p) for p in table.split("."))
        prof = profile_relation(con, rel, privacy_mode=privacy_mode, reference=reference,
                                strict_pushdown=strict_pushdown)
        prof["source"] = {"kind": scheme, "table": table, "pushdown": strict_pushdown}
        return prof
    finally:
        con.close()


def profile_sqlalchemy(url: str, table: str | None, privacy_mode: str = "standard") -> dict:
    """Strict push-down through SQLAlchemy: aggregates only, compiled for the target dialect."""
    from sqlalchemy import Table, MetaData, case, cast, create_engine, distinct, func, select
    from sqlalchemy.sql.sqltypes import Boolean, Date, DateTime, Float, Integer, Numeric

    if not table:
        raise ValueError("--table is required for warehouse sources")
    engine = create_engine(url)
    schema, _, name = table.rpartition(".")
    md = MetaData()
    t = Table(name, md, autoload_with=engine, schema=schema or None)
    strict = privacy_mode == "strict"
    with engine.connect() as conn:
        n = conn.execute(select(func.count()).select_from(t)).scalar() or 0
        cols = {}
        for col in t.columns:
            typ = col.type
            numeric = isinstance(typ, (Integer, Numeric, Float)) and not isinstance(typ, Boolean)
            is_dt = isinstance(typ, (Date, DateTime))
            exprs = [func.count(col), func.count(distinct(col))]
            if numeric:
                exprs += [func.min(col), func.max(col), func.avg(col),
                          func.sum(case((col < 0, 1), else_=0)), func.sum(case((col == 0, 1), else_=0)),
                          func.sum(case((col != cast(col, Integer), 1), else_=0))]
            elif not is_dt:
                exprs += [func.max(func.length(col))]
            r = conn.execute(select(*exprs).select_from(t)).fetchone()
            nn = int(r[0] or 0)
            st = {"dtype": "float64" if isinstance(typ, (Numeric, Float)) else "int64" if numeric else
                  "datetime64[ns]" if is_dt else "object",
                  "null_count": n - nn, "null_percentage": round((n - nn) / n * 100, 2) if n else 0.0,
                  "unique_count": int(r[1] or 0), "is_numeric": numeric, "event_time": False}
            if numeric and nn:
                frac = 0 if isinstance(typ, Integer) else int(r[7] or 0)
                st.update({"negative_count": int(r[5] or 0), "zero_count": int(r[6] or 0),
                           "fractional_percentage": round(frac / nn * 100, 2) if frac else 0.0})
                if not strict and n >= 10:
                    st.update({"min": float(r[2]), "max": float(r[3]), "mean": float(r[4])})
                else:
                    st["extrema_suppressed"] = True
            elif not is_dt and nn:
                st["max_length"] = int(r[2] or 0)
            cols[col.name] = st
        sub = select(*t.columns).distinct().subquery()
        distinct_rows = conn.execute(select(func.count()).select_from(sub)).scalar() or 0
    from core.vocab import is_event_time
    for c in cols:
        cols[c]["event_time"] = is_event_time(c)
    return {"total_rows": int(n), "total_columns": len(cols), "profile_version": 3, "engine": "sqlalchemy",
            "privacy_mode": "strict" if strict else "standard", "small_n_suppressed": n < 10,
            "detector_mode": "strict-pushdown", "columns": cols,
            "dataset_checks": {"duplicate_row_count": int(n - distinct_rows), "arithmetic_checks": []},
            "source": {"kind": engine.dialect.name, "table": table, "pushdown": True}}
