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
    return con


def dataset_key(filename: str | None, explicit: str | None = None) -> str:
    return (explicit or filename or "dataset").strip().lower()


def snapshot(metadata: dict) -> dict:
    return {"total_rows": metadata.get("total_rows", 0),
            "columns": {c: {k: s[k] for k in _SNAP_KEYS if k in s} for c, s in metadata.get("columns", {}).items()}}


def schema_hash(metadata: dict) -> str:
    sig = sorted((c, s.get("dtype")) for c, s in metadata.get("columns", {}).items())
    return hashlib.sha256(json.dumps(sig).encode()).hexdigest()


def record(key: str, provenance: dict, standard: str, scores: dict, opinion: str, metadata: dict) -> None:
    try:
        with _lock, _conn() as con:
            con.execute(
                "INSERT INTO runs (dataset_key, fingerprint, created_at, standard, score, binary_score, coverage, "
                "opinion, blockers, dims, schema_hash, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, provenance["fingerprint"], datetime.now(timezone.utc).isoformat(), standard,
                 scores.get("health_score"), scores.get("binary_score"), scores.get("coverage"), opinion,
                 len(scores.get("blockers") or []), json.dumps(scores.get("dimension_scores", {})),
                 schema_hash(metadata), json.dumps(snapshot(metadata))))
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
