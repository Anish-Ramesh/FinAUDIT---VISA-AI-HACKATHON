"""
Metadata-only audit history (SQLite, append-only).

Stores, per audit: dataset key, fingerprint, standard, scores, dimension scores
and a schema snapshot (column name -> dtype, null %, distinct count). No value
and no row is ever stored. This makes schema drift a live rule (the previous
audit of the same dataset is the automatic baseline) and gives trend lines.
"""
import hashlib
import json
import os
import sqlite3
import threading
import zlib
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.environ.get("FINAUDIT_HISTORY_DB", Path(__file__).resolve().parent.parent / "data" / "finaudit.db"))
_lock = threading.Lock()
_SNAP_KEYS = ("dtype", "null_percentage", "unique_count", "is_numeric", "pan_luhn_match_percentage",
              "email_match_percentage", "freetext_pii_percentage")


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, dataset_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL, standard TEXT, score REAL, binary_score REAL, coverage REAL, opinion TEXT,
        blockers INTEGER, dims TEXT, schema_hash TEXT, snapshot TEXT)""")
    con.execute("CREATE INDEX IF NOT EXISTS runs_key ON runs(dataset_key, id)")
    have = {r[1] for r in con.execute("PRAGMA table_info(runs)").fetchall()}
    for col, typ in (("filename", "TEXT"), ("n_rows", "INTEGER"), ("n_cols", "INTEGER"), ("metadata", "TEXT"),
                     ("provenance", "TEXT"), ("aliases", "TEXT"), ("report", "BLOB")):
        if col not in have:  # migrate older databases in place
            con.execute(f"ALTER TABLE runs ADD COLUMN {col} {typ}")
    return con


def dataset_key(filename: str | None, explicit: str | None = None) -> str:
    return (explicit or filename or "dataset").strip().lower()


def snapshot(metadata: dict) -> dict:
    return {"total_rows": metadata.get("total_rows", 0),
            "columns": {c: {k: s[k] for k in _SNAP_KEYS if k in s} for c, s in metadata.get("columns", {}).items()}}


def schema_hash(metadata: dict) -> str:
    sig = sorted((c, s.get("dtype")) for c, s in metadata.get("columns", {}).items())
    return hashlib.sha256(json.dumps(sig).encode()).hexdigest()


def _pack(report: dict | None):
    return zlib.compress(json.dumps(report, separators=(",", ":")).encode(), 6) if report else None


def _unpack(blob) -> dict | None:
    return json.loads(zlib.decompress(blob)) if blob else None


def record(key: str, provenance: dict, standard: str, scores: dict, opinion: str, metadata: dict,
           filename: str | None = None, aliases: dict | None = None, report: dict | None = None) -> None:
    """Store one audit. ``metadata`` is the projection (statistics, no values); with the signed
    provenance it lets the History page reopen the audit through the signed re-evaluate path."""
    try:
        with _lock, _conn() as con:
            con.execute(
                "INSERT INTO runs (dataset_key, fingerprint, created_at, standard, score, binary_score, coverage, "
                "opinion, blockers, dims, schema_hash, snapshot, filename, n_rows, n_cols, metadata, provenance, "
                "aliases, report) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, provenance["fingerprint"], datetime.now(timezone.utc).isoformat(), standard,
                 scores.get("health_score"), scores.get("binary_score"), scores.get("coverage"), opinion,
                 len(scores.get("blockers") or []), json.dumps(scores.get("dimension_scores", {})),
                 schema_hash(metadata), json.dumps(snapshot(metadata)), filename or key,
                 metadata.get("total_rows"), metadata.get("total_columns"), json.dumps(metadata),
                 json.dumps(provenance), json.dumps(aliases) if aliases else None, _pack(report)))
    except sqlite3.Error as e:
        print(f"⚠️  [History] not recorded: {e}")


def previous_snapshot(key: str, current_schema_hash: str | None = None) -> dict | None:
    """Most recent earlier snapshot of the same dataset, preferring a different schema
    (so re-scoring the same upload under another standard is not mistaken for drift)."""
    try:
        with _lock, _conn() as con:
            row = con.execute("SELECT fingerprint, created_at, snapshot, schema_hash FROM runs WHERE dataset_key=? "
                              "ORDER BY id DESC LIMIT 1", (key,)).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    return {"fingerprint": row[0], "created_at": row[1], "metadata": json.loads(row[2]),
            "same_schema": row[3] == current_schema_hash}


def by_fingerprint(fp: str) -> dict | None:
    try:
        with _lock, _conn() as con:
            row = con.execute("SELECT dataset_key, created_at, snapshot FROM runs WHERE fingerprint=? "
                              "ORDER BY id DESC LIMIT 1", (fp,)).fetchone()
    except sqlite3.Error:
        return None
    return {"dataset_key": row[0], "created_at": row[1], "metadata": json.loads(row[2])} if row else None


def trend(key: str, limit: int = 50) -> list:
    try:
        with _lock, _conn() as con:
            rows = con.execute("SELECT created_at, standard, score, binary_score, coverage, opinion, blockers, "
                               "fingerprint, schema_hash FROM runs WHERE dataset_key=? ORDER BY id DESC LIMIT ?",
                               (key, limit)).fetchall()
    except sqlite3.Error:
        return []
    cols = ("created_at", "standard", "score", "binary_score", "coverage", "opinion", "blockers", "fingerprint",
            "schema_hash")
    return [dict(zip(cols, r)) for r in reversed(rows)]


def datasets(limit: int = 30) -> list:
    try:
        with _lock, _conn() as con:
            rows = con.execute("SELECT dataset_key, count(*), max(created_at) FROM runs GROUP BY dataset_key "
                               "ORDER BY max(id) DESC LIMIT ?", (limit,)).fetchall()
    except sqlite3.Error:
        return []
    return [{"dataset_key": k, "runs": n, "last": t} for k, n, t in rows]


def search(q: str | None = None, standard: str | None = None, opinion: str | None = None,
           days: int | None = None, blockers_only: bool = False, limit: int = 200) -> list:
    """Filtered list of audits for the History page (newest first)."""
    where, args = [], []
    if q:
        where.append("(lower(coalesce(filename, dataset_key)) LIKE ? OR fingerprint LIKE ?)")
        args += [f"%{q.lower()}%", f"{q.lower()}%"]
    if standard:
        where.append("standard = ?")
        args.append(standard)
    if opinion:
        where.append("opinion = ?")
        args.append(opinion)
    if days:
        from datetime import timedelta
        where.append("created_at >= ?")
        args.append((datetime.now(timezone.utc) - timedelta(days=days)).isoformat())
    if blockers_only:
        where.append("blockers > 0")
    sql = ("SELECT id, created_at, coalesce(filename, dataset_key), dataset_key, standard, score, binary_score, "
           "coverage, opinion, blockers, fingerprint, n_rows, n_cols, metadata IS NOT NULL FROM runs"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?")
    try:
        with _lock, _conn() as con:
            rows = con.execute(sql, (*args, max(1, min(limit, 1000)))).fetchall()
    except sqlite3.Error:
        return []
    cols = ("id", "created_at", "filename", "dataset_key", "standard", "score", "binary_score", "coverage", "opinion",
            "blockers", "fingerprint", "rows", "columns", "reopenable")
    return [dict(zip(cols, r)) for r in rows]


def run(run_id: int) -> dict | None:
    """One audit for the History page: the stored signed report (opens instantly) and the ids of the
    same profile's latest audits under the other standards (so switching standard is instant too)."""
    try:
        with _lock, _conn() as con:
            r = con.execute("SELECT coalesce(filename, dataset_key), dataset_key, standard, metadata, provenance, "
                            "aliases, report FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not r or not r[3]:
                return None
            others = con.execute("SELECT id, standard, provenance, aliases FROM runs WHERE dataset_key = ? "
                                 "AND report IS NOT NULL ORDER BY id DESC", (r[1],)).fetchall()
    except sqlite3.Error:
        return None
    prov = json.loads(r[4])
    mhash = (prov.get("record") or {}).get("metadata_hash")
    siblings = {}
    for oid, std, oprov, oal in others:
        if std == r[2] or std in siblings or oal != r[5]:
            continue
        if (json.loads(oprov).get("record") or {}).get("metadata_hash") == mhash:
            siblings[std] = oid
    report = _unpack(r[6])
    if report:
        report["provenance"] = prov   # the provenance this instance signed (see load_seed)
    return {"filename": r[0], "dataset_key": r[1], "standard": r[2], "metadata": json.loads(r[3]),
            "provenance": prov, "aliases": json.loads(r[5]) if r[5] else None,
            "report": report, "siblings": siblings}


_COLS = ("dataset_key, fingerprint, created_at, standard, score, binary_score, coverage, opinion, blockers, dims, "
         "schema_hash, snapshot, filename, n_rows, n_cols, metadata, provenance, aliases, report")


def load_seed(seed_path: Path, resign) -> int:
    """Import committed demo audits into an EMPTY history (hosted demos whose disk is wiped on restart).

    Rows keep their original timestamps, scores and metadata. Each attested record is re-signed with
    this instance's key via ``resign(record) -> provenance`` (the fingerprint is the hash of the record,
    so it is unchanged), which makes History "Open" and the ledger lookup work on any deployment
    without ever sharing a private key.
    """
    seed_path = Path(seed_path)
    if not seed_path.exists():
        return 0
    with _lock, _conn() as con:
        if con.execute("SELECT count(*) FROM runs").fetchone()[0]:
            return 0
    src = sqlite3.connect(seed_path)
    try:
        have = {c[1] for c in src.execute("PRAGMA table_info(runs)").fetchall()}
        cols = _COLS if "report" in have else _COLS.replace(", report", ", NULL")
        rows = src.execute(f"SELECT {cols} FROM runs ORDER BY id").fetchall()
    finally:
        src.close()
    out = []
    for row in rows:
        prov = resign(json.loads(row[16])["record"])
        if prov["fingerprint"] != row[1]:
            continue  # record does not hash to its fingerprint: skip rather than import a mismatch
        out.append(row[:16] + (json.dumps(prov),) + row[17:])
    with _lock, _conn() as con:
        con.executemany(f"INSERT INTO runs ({_COLS}) VALUES ({','.join('?' * 19)})", out)
    return len(out)
