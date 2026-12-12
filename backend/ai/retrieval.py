"""
Regulatory retrieval: an embedded, dependency-free BM25 index over the clause
corpus in ``regulations.json``. Deterministic (same input -> same clauses),
offline, and every citation it returns exists in the corpus, so the narrative
verifier can reject any clause id the model invents.
"""
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

CORPUS_PATH = Path(__file__).with_name("regulations.json")
_TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "of", "and", "or", "is", "are", "to", "in", "for", "on", "by", "with", "be", "as",
        "that", "it", "any", "data", "no", "not"}


def _tokens(text: str) -> list:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOP]


@lru_cache(maxsize=1)
def corpus() -> dict:
    return json.loads(CORPUS_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _index():
    docs = corpus()["clauses"]
    toks = [_tokens(" ".join([d["id"], d["title"], d["summary"], d.get("keywords", ""), d["standard"]]))
            for d in docs]
    df = Counter(t for ts in toks for t in set(ts))
    avgdl = sum(map(len, toks)) / max(len(toks), 1)
    by_rule = {}
    for d in docs:
        for r in d.get("rules", []):
            by_rule.setdefault(r, []).append(d)
    return docs, toks, df, avgdl, by_rule


def search(query: str, k: int = 3, standard: str | None = None) -> list:
    docs, toks, df, avgdl, _ = _index()
    q = _tokens(query)
    n = len(docs)
    scored = []
    for d, ts in zip(docs, toks):
        tf = Counter(ts)
        s = 0.0
        for t in q:
            if t not in tf:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * len(ts) / avgdl))
        if standard and d["standard"] == standard:
            s *= 1.3
        if s > 0:
            scored.append((s, d))
    scored.sort(key=lambda x: -x[0])
    return [_public(d) for _, d in scored[:k]]


def _public(d: dict) -> dict:
    return {"id": d["id"], "title": d["title"], "summary": d["summary"], "standard": d["standard"]}


def citations_for_rule(rule_key: str, rule: dict, standard: str, k: int = 2) -> list:
    """Mapped clauses first (same standard preferred), then BM25 on the finding."""
    _, _, _, _, by_rule = _index()
    mapped = sorted(by_rule.get(rule_key, []), key=lambda d: d["standard"] != standard)
    out = [_public(d) for d in mapped[:k]]
    if len(out) < k:
        for d in search(f"{rule_key.replace('_', ' ')} {rule.get('details', '')}", k=k + 2, standard=standard):
            if d["id"] not in {o["id"] for o in out}:
                out.append(d)
            if len(out) >= k:
                break
    return out


def known_ids() -> set:
    return {d["id"] for d in corpus()["clauses"]}


def notice() -> str:
    return corpus()["_notice"]
