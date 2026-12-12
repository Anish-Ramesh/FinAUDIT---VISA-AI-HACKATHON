"""
External reference data via Apizie (https://apizie.tech).

Privacy rule: this module only *downloads public reference data* (currency
lists, FX rates) or, when the operator opts in, looks up *public identifiers*
(LEIs, tickers). It never receives a dataset, a profile or a row.

Free plan (works with any key):
  * finance:open-er-api/latest  -> live list of traded currency codes + rates
  * finance:fx/latest           -> ECB reference rates (via Frankfurter)
Apizie Finance plan (premium; reported as "plan_required" otherwise):
  * finance:gleif/lei           -> LEI registration status
  * official:company/profile    -> SEC EDGAR + GLEIF company profile

Every successful answer keeps Apizie's ``source`` block so the UI and the
report can cite publisher, URL and retrieval time.
"""
import json
import os
import threading
import time
from pathlib import Path

import requests

BASE = os.environ.get("APIZIE_BASE_URL", "https://www.apizie.tech/v1")
CACHE_TTL = int(os.environ.get("APIZIE_CACHE_SECONDS", str(24 * 3600)))
CACHE_PATH = Path(os.environ.get("FINAUDIT_REFERENCE_CACHE",
                                 Path(__file__).resolve().parent.parent / "data" / "reference_cache.json"))
_lock = threading.Lock()
_mem: dict = {}


def api_key() -> str:
    if "APIZIE_API_KEY" in os.environ:  # an explicit setting (even empty) wins over backend/.env
        return os.environ["APIZIE_API_KEY"]
    from ai.agent import get_local_key
    return get_local_key("APIZIE_API_KEY")


def configured() -> bool:
    return bool(api_key())


class ReferenceError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def _load_disk():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_disk(data):
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def _get(path: str, params: dict | None = None, cache_key: str | None = None, ttl: int = CACHE_TTL) -> dict:
    key = cache_key or f"{path}?{json.dumps(params or {}, sort_keys=True)}"
    with _lock:
        if not _mem:
            _mem.update(_load_disk())
        hit = _mem.get(key)
        if hit and time.time() - hit["at"] < ttl:
            return hit["body"]
    k = api_key()
    if not k:
        raise ReferenceError("no_key", "APIZIE_API_KEY is not configured")
    try:
        r = requests.get(f"{BASE}/{path}", params=params, headers={"x-api-key": k}, timeout=20)
        body = r.json()
    except (requests.RequestException, ValueError) as e:
        if hit:  # serve stale data rather than nothing
            return hit["body"]
        raise ReferenceError("unreachable", f"Apizie request failed: {e}")
    if "error" in body:
        err = body["error"]
        raise ReferenceError(err.get("code", "error"), err.get("message", "Apizie error"))
    with _lock:
        _mem[key] = {"at": time.time(), "body": body}
        _save_disk(_mem)
    return body


def _source(body: dict) -> dict:
    s = body.get("source") or {}
    return {"provider": s.get("provider") or s.get("publisher") or body.get("project"),
            "url": s.get("url"), "retrieved_at": s.get("retrievedAt") or body.get("timestamp"),
            "official": bool(s.get("official")), "attribution": s.get("attribution"),
            "via": "Apizie (apizie.tech)", "project": body.get("project")}


# ---------------------------------------------------------------------------
def live_currencies() -> dict:
    """Currency codes with a live market rate today (free plan)."""
    body = _get("finance:open-er-api/latest", {"base": "USD"})
    codes = sorted((body.get("data") or {}).get("rates", {}).keys())
    return {"currencies": codes, "source": _source(body),
            "as_of": (body.get("data") or {}).get("time_last_update_utc")}


def fx_rates(base: str = "USD", symbols: list | None = None) -> dict:
    """ECB reference rates (free plan); falls back to open-er-api for non-ECB currencies."""
    out = {"base": base, "rates": {}, "sources": []}
    try:
        body = _get("finance:fx/latest", {"base": base})
        out["rates"].update((body.get("data") or {}).get("rates", {}))
        out["date"] = (body.get("data") or {}).get("date")
        out["sources"].append(_source(body))
    except ReferenceError:
        pass
    missing = [s for s in (symbols or []) if s not in out["rates"] and s != base]
    if missing or not out["rates"]:
        body = _get("finance:open-er-api/latest", {"base": base})
        rates = (body.get("data") or {}).get("rates", {})
        for s in (missing or rates):
            if s in rates:
                out["rates"][s] = rates[s]
        out["sources"].append(_source(body))
    out["rates"][base] = 1.0
    if symbols:
        out["rates"] = {k: v for k, v in out["rates"].items() if k in set(symbols) | {base}}
    return out


def lei_lookup(leis: list) -> dict:
    """LEI registration status (Apizie Finance plan). Public identifiers only."""
    results, source = {}, None
    for lei in list(dict.fromkeys(leis))[:100]:
        body = _get("finance:gleif/lei", {"lei": lei})
        recs = (body.get("data") or {}).get("records") or (body.get("data") or {}).get("data") or []
        rec = recs[0] if isinstance(recs, list) and recs else (body.get("data") or {})
        status = (rec.get("registrationStatus") or rec.get("status") or
                  ((rec.get("attributes") or {}).get("registration") or {}).get("status"))
        results[lei] = {"found": bool(rec), "status": status}
        source = source or _source(body)
    return {"results": results, "source": source}


def company_profile(company: str) -> dict:
    """SEC EDGAR + GLEIF company profile (Apizie Finance plan)."""
    body = _get("official:company/profile", {"company": company}, ttl=6 * 3600)
    return {"data": body.get("data"), "source": _source(body)}


def reference_for_profiling(enabled: bool = True) -> dict | None:
    """Reference block handed to the profiler (public data only)."""
    if not enabled or not configured():
        return None
    try:
        lc = live_currencies()
        return {"currencies": lc["currencies"], "currency_source": lc["source"], "currency_as_of": lc["as_of"]}
    except ReferenceError as e:
        return {"currencies": [], "error": e.code, "message": e.message}


def status() -> dict:
    out = {"configured": configured(), "free": {}, "premium": {}}
    if not configured():
        return out
    for name, fn in (("live_currencies", live_currencies), ("fx_rates", lambda: fx_rates("USD", ["EUR"]))):
        try:
            fn()
            out["free"][name] = "ok"
        except ReferenceError as e:
            out["free"][name] = e.code
    for name, fn in (("gleif_lei", lambda: lei_lookup(["5493001KJTIIGC8Y1R12"])),
                     ("company_profile", lambda: company_profile("AAPL"))):
        try:
            fn()
            out["premium"][name] = "ok"
        except ReferenceError as e:
            out["premium"][name] = e.code
    return out
