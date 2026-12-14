"""FinAUDIT HTTP API — Phase 2.1."""
import io
import os
import time

import numpy as np
import pandas as pd
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ai import retrieval
from ai.agent import chat_about_dataset, llm_available, run_advisory_agent, suggest_mappings
from core.rules_engine import STANDARDS, RulesEngine, resolve_standard
from core.vocab import CONCEPTS, matches_concept
from services import history, reference
from services.drift import compute_drift
from services.ingestion import MAX_UPLOAD_MB, load_data, profile_dataset
from services.provenance import provenance_service
from services.scoring import calculate_scores, opinion_for

router = APIRouter()
REQUIRE_SIGNED = os.environ.get("FINAUDIT_REQUIRE_SIGNED_CONTEXT", "1") != "0"


def _matrix(metadata: dict, baseline=None, aliases=None) -> dict:
    eng = RulesEngine(metadata, baseline=baseline, aliases=aliases)
    out = {}
    for std in STANDARDS:
        sc = calculate_scores(eng.run_compliance(std))
        out[std] = {k: sc[k] for k in ("overall_score", "binary_score", "legacy_score", "coverage", "rule_counts",
                                       "blockers")}
        out[std]["opinion"] = opinion_for(sc["overall_score"], sc["blockers"])
    return out


def _market_context(metadata: dict) -> dict | None:
    """FX-normalised volume from per-currency aggregates (public rates only; no value leaves)."""
    abc = (metadata.get("dataset_checks") or {}).get("amount_by_currency")
    if not abc or not abc.get("totals") or not reference.configured():
        return None
    try:
        fx = reference.fx_rates("USD", list(abc["totals"]))
    except reference.ReferenceError as e:
        return {"error": e.code}
    per, missing = {}, []
    for ccy, total in abc["totals"].items():
        rate = fx["rates"].get(ccy)
        if rate:
            per[ccy] = round(total / rate, 2)
        else:
            missing.append(ccy)
    return {"base": "USD", "amount_column": abc["amount_column"], "total_usd": round(sum(per.values()), 2),
            "by_currency_usd": per, "unconverted": missing, "rates_date": fx.get("date"), "sources": fx["sources"],
            "pooled_small_groups": abc.get("pooled_small_groups", 0)}


async def _evaluate(filename, metadata, standard, *, baseline=None, aliases=None, dataset_key=None,
                    auto_baseline=True, market=True, record=True):
    key = history.dataset_key(filename, dataset_key)
    base_info = None
    if baseline is None and auto_baseline:
        prev = history.previous_snapshot(key, history.schema_hash(metadata))
        if prev:
            baseline, base_info = prev["metadata"], {"fingerprint": prev["fingerprint"],
                                                     "created_at": prev["created_at"], "source": "history",
                                                     "same_schema": prev["same_schema"]}
    elif baseline is not None:
        base_info = {"fingerprint": baseline.pop("_fingerprint", None), "source": "client-supplied (signed)"}

    t0 = time.perf_counter()
    engine = RulesEngine(metadata, baseline=baseline, aliases=aliases)
    rules = engine.run_compliance(standard)
    scores = calculate_scores(rules)
    engine_ms = round((time.perf_counter() - t0) * 1000, 3)
    column_map = engine.column_map()
    try:
        analysis, artifacts = await run_advisory_agent(scores, metadata, standard, column_map)
    except Exception as e:  # final guard: the narrative can fail, the audit cannot
        from ai.agent import deterministic_analysis
        from services.remediation import build_artifacts
        analysis = deterministic_analysis(scores, standard, f"Agent pipeline error: {e}")
        artifacts = build_artifacts(rules, column_map, metadata, standard)
    market_context = _market_context(metadata) if market else None
    report = {
        "filename": filename, "standard": standard, "dataset_key": key, "metadata": metadata, "scores": scores,
        "opinion": opinion_for(scores["health_score"], scores["blockers"]), "analysis": analysis,
        "artifacts": artifacts, "aliases": aliases or None, "baseline": base_info,
        "market_context": market_context, "matrix": _matrix(metadata, baseline, aliases), "column_map": column_map,
        "baseline_used": bool(baseline), "timings": {"engine_ms": engine_ms},
    }
    from services.provenance import report_extras
    attested = provenance_service.build_record(filename, standard, scores, metadata, analysis, report_extras(report))
    report["provenance"] = provenance_service.sign_record(attested)
    if record:
        history.record(key, report["provenance"], standard, scores, report["opinion"], metadata, filename, aliases,
                       report=report)
    return report


def _lei_registry(df: pd.DataFrame, metadata: dict) -> dict | None:
    """Opt-in: look up distinct LEIs (public identifiers) inside the request boundary; keep counts only."""
    cols = [c for c, s in metadata["columns"].items()
            if matches_concept(c, "lei") or s.get("lei_shape_percentage", 0) >= 80]
    if not cols:
        return None
    leis = pd.unique(pd.concat([df[c].dropna().astype(str).str.strip().str.upper() for c in cols]))[:100].tolist()
    try:
        res = reference.lei_lookup(leis)
    except reference.ReferenceError as e:
        return {"lei": {"status": e.code, "message": e.message}}
    found = [r for r in res["results"].values() if r["found"]]
    active = [r for r in found if str(r.get("status") or "").upper() in ("ISSUED", "ACTIVE", "LAPSED_NO")]
    return {"lei": {"status": "ok", "checked": len(leis), "found": len(found), "active": len(active),
                    "unknown": len(leis) - len(found), "source": res["source"]}}


@router.get("/health")
def health():
    return {"status": "ok", "version": "2.1.0", "llm": llm_available(), "max_upload_mb": MAX_UPLOAD_MB,
            "key_id": provenance_service.key_id(), "key_source": provenance_service.key_source,
            "standards": STANDARDS, "profiler": os.environ.get("FINAUDIT_PROFILER", "auto"),
            "signed_context_required": REQUIRE_SIGNED, "reference_data": reference.configured()}


@router.post("/analyze")
async def analyze_data(file: UploadFile = File(...), standard: str = Form("General Transaction"),
                       privacy_mode: str = Form("standard"), reference_checks: bool = Form(False),
                       dataset_key: str = Form(None)):
    t0 = time.perf_counter()
    df = await load_data(file)
    try:
        if len(df.columns) == 0 or len(df) == 0:
            raise HTTPException(status_code=422, detail="The file has no data rows (empty or headers only).")
        ref = reference.reference_for_profiling(reference_checks)
        metadata = profile_dataset(df, privacy_mode=privacy_mode, reference=ref)
        if reference_checks and reference.configured():
            checks = _lei_registry(df, metadata)
            if checks:
                metadata["reference_checks"] = checks
    finally:
        del df  # the privacy boundary: raw rows end here
    profile_ms = round((time.perf_counter() - t0) * 1000, 2)
    result = await _evaluate(file.filename, metadata, resolve_standard(standard), dataset_key=dataset_key,
                             market=reference_checks)
    result["timings"]["profile_ms"] = profile_ms
    return result


class ReEvaluateRequest(BaseModel):
    metadata: dict
    standard: str = "General Transaction"
    filename: str = "dataset"
    dataset_key: str | None = None
    provenance: dict | None = None
    aliases: dict | None = None
    baseline: dict | None = None
    baseline_provenance: dict | None = None
    baseline_fingerprint: str | None = None
    record: bool = True          # False for background pre-computation (keeps History to real audits)
    market_context: dict | None = None


def _require(ok_reason):
    ok, reason = ok_reason
    if REQUIRE_SIGNED and not ok:
        raise HTTPException(status_code=403, detail=f"Signed context required: {reason}")


@router.post("/analyze/re-evaluate")
async def re_evaluate(req: ReEvaluateRequest):
    _require(provenance_service.verify_context(req.provenance, metadata=req.metadata))
    baseline = None
    if req.baseline_fingerprint:
        hit = history.by_fingerprint(req.baseline_fingerprint)
        if not hit:
            raise HTTPException(status_code=404, detail="Baseline fingerprint not found in audit history")
        baseline = {**hit["metadata"], "_fingerprint": req.baseline_fingerprint}
    elif req.baseline is not None:
        _require(provenance_service.verify_context(req.baseline_provenance, metadata=req.baseline))
        baseline = {**req.baseline, "_fingerprint": (req.baseline_provenance or {}).get("fingerprint")}
    aliases = {c: a for c, a in (req.aliases or {}).items() if a in CONCEPTS} or None
    return await _evaluate(req.filename, req.metadata, resolve_standard(req.standard), baseline=baseline,
                           aliases=aliases, dataset_key=req.dataset_key, market=bool(req.market_context),
                           record=req.record)


class MetadataRequest(BaseModel):
    metadata: dict
    provenance: dict | None = None
    column_map: dict | None = None


@router.post("/analyze/matrix")
def matrix(req: MetadataRequest):
    return _matrix(req.metadata)


@router.post("/mapping/suggest")
async def mapping_suggest(req: MetadataRequest):
    """Propose semantic concepts for unmapped columns from names + statistics only (human confirms)."""
    _require(provenance_service.verify_context(req.provenance, metadata=req.metadata))
    cmap = req.column_map or RulesEngine(req.metadata).column_map()
    return await suggest_mappings(req.metadata, cmap)


class DriftRequest(BaseModel):
    baseline: dict
    current: dict


@router.post("/drift")
def drift(req: DriftRequest):
    return compute_drift(req.baseline, req.current)


@router.get("/history")
def history_trend(dataset: str | None = None):
    if not dataset:
        return {"datasets": history.datasets()}
    return {"dataset": dataset, "runs": history.trend(history.dataset_key(dataset))}


@router.get("/history/runs")
def history_runs(q: str | None = None, standard: str | None = None, opinion: str | None = None,
                 days: int | None = None, blockers: bool = False, limit: int = 200):
    rows = history.search(q, standard, opinion, days, blockers, limit)
    scores = [r["score"] for r in rows if r["score"] is not None]
    return {"runs": rows, "summary": {
        "count": len(rows), "datasets": len({r["dataset_key"] for r in rows}),
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "adverse": sum(1 for r in rows if r["opinion"] == "Adverse"),
        "with_blockers": sum(1 for r in rows if r["blockers"])}}


@router.get("/history/run/{run_id}")
def history_run(run_id: int):
    hit = history.run(run_id)
    if not hit:
        raise HTTPException(status_code=404, detail="Audit not found or stored before reopening was supported")
    return hit


@router.get("/rules")
def rule_catalogue():
    eng = RulesEngine({"total_rows": 0, "columns": {}})
    return {std: [{"id": k, "dimension": v["dimension"], "weight": v["weight"], "kind": v["kind"],
                   "severity": v["severity"]} for k, v in eng.run_compliance(std).items()] for std in STANDARDS}


@router.get("/regulations")
def regulations(q: str | None = None, standard: str | None = None):
    if q:
        return {"notice": retrieval.notice(), "results": retrieval.search(q, k=8, standard=standard)}
    return {"notice": retrieval.notice(), "clauses": retrieval.corpus()["clauses"]}


class ChatRequest(BaseModel):
    question: str = Field(..., max_length=4000)
    context: dict
    history: list = []
    provenance: dict | None = None


@router.post("/chat")
async def chat(req: ChatRequest):
    ctx = req.context or {}
    _require(provenance_service.verify_context(req.provenance, metadata=ctx.get("metadata"),
                                               scores=ctx.get("scores"), analysis=ctx.get("analysis")))
    return {"response": await chat_about_dataset(req.question, ctx, req.history)}


@router.get("/public-key")
@router.get("/attestation/public-key")
def public_key():
    return {"algorithm": "RSA-PSS-SHA256", "salt_length": 222, "key_id": provenance_service.key_id(),
            "public_key_pem": provenance_service.public_key_pem()}


class VerifyRequest(BaseModel):
    provenance: dict
    report: dict | None = None


@router.post("/verify")
def verify(req: VerifyRequest):
    return provenance_service.verify(req.provenance, req.report)


@router.get("/ledger")
def ledger(limit: int = 25):
    return {"integrity": provenance_service.verify_ledger(),
            "entries": provenance_service.ledger(max(1, min(limit, 200)))}


@router.get("/ledger/{fingerprint}")
def ledger_entry(fingerprint: str):
    hit = next((e for e in provenance_service.ledger(5000) if e["fingerprint"] == fingerprint), None)
    return {"found": bool(hit), "entry": hit, "integrity": provenance_service.verify_ledger(),
            "key_id": provenance_service.key_id()}


# ---- external reference data (Apizie) --------------------------------------
@router.get("/reference/status")
def reference_status():
    return reference.status()


@router.get("/reference/fx")
def reference_fx(base: str = "USD", symbols: str = ""):
    try:
        return reference.fx_rates(base.upper(), [s.strip().upper() for s in symbols.split(",") if s.strip()] or None)
    except reference.ReferenceError as e:
        raise HTTPException(status_code=502, detail={"code": e.code, "message": e.message})


@router.get("/reference/company")
def reference_company(symbol: str):
    try:
        return reference.company_profile(symbol.strip().upper()[:12])
    except reference.ReferenceError as e:
        if e.code == "finance_plan_required":  # an expected state, not a server error
            return {"status": "plan_required", "message": e.message}
        raise HTTPException(status_code=502, detail={"code": e.code, "message": e.message})


@router.get("/reference/lei")
def reference_lei(lei: str):
    from services.ingestion import _lei_ok
    lei = lei.strip().upper()[:20]
    out = {"lei": lei, "checksum_valid": _lei_ok(lei)}
    try:
        out["registry"] = reference.lei_lookup([lei])
    except reference.ReferenceError as e:
        out["registry"] = {"status": e.code, "message": e.message}
    return out


@router.get("/sample-dataset")
def sample_dataset(kind: str = "governed", rows: int = 500):
    """Synthetic demo data (no real persons)."""
    df = _sample_frame(kind, rows)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="finaudit_sample_{kind}.csv"'})


_VERIFY_SAMPLE: dict = {}


@router.get("/verify/sample")
async def verify_sample():
    """A genuine signed report (Dataset 1) and a tampered copy of it, for the verification demo.

    Generated once per process, signed with this instance's key and appended to its
    ledger, so the ledger lookup finds it. Not recorded in audit history.
    """
    if "genuine" not in _VERIFY_SAMPLE:
        import copy
        df = _sample_frame("governed", 800)
        metadata = profile_dataset(df, privacy_mode="standard")
        del df
        genuine = await _evaluate("dataset1_clean_payments.csv", metadata, resolve_standard("PCI DSS"),
                                  auto_baseline=False, market=False, record=False)
        tampered = copy.deepcopy(genuine)
        tampered["filename"] = "dataset1_clean_payments_EDITED.csv"
        for target in (tampered["scores"], tampered["provenance"]["record"]):
            target["health_score"] = 99.5      # someone "improves" the score after signing
        tampered["opinion"] = "Unqualified"
        _VERIFY_SAMPLE.update(genuine=genuine, tampered=tampered)
    return _VERIFY_SAMPLE


def _sample_frame(kind: str, rows: int) -> pd.DataFrame:
    from benchmarks.datasets import fake_leis, fake_pans
    rows = max(40, min(rows, 5000))
    rng = np.random.default_rng(7)
    now = pd.Timestamp.now().normalize()
    countries = np.array(["US", "GB", "IN", "DE", "SG"])
    ccy = {"US": "USD", "GB": "GBP", "IN": "INR", "DE": "EUR", "SG": "SGD"}
    cty = rng.choice(countries, rows)
    sub = np.round(rng.lognormal(4.5, 1.4, rows), 2)
    tax = (sub * 0.08).round(2)
    ttype = rng.choice(["PURCHASE", "PURCHASE", "PURCHASE", "REFUND"], rows)
    sign = np.where(ttype == "REFUND", -1, 1)
    df = pd.DataFrame({
        "transaction_id": [f"TXN{100000 + i}" for i in range(rows)],
        "transaction_type": ttype,
        "customer_id": [f"C{rng.integers(1000, 9999)}" for _ in range(rows)],
        "kyc_document_id": [f"KYC{rng.integers(10**6, 10**7)}" for _ in range(rows)],
        "account_id": [f"AC{rng.integers(10**5, 10**6)}" for _ in range(rows)],
        "counterparty_lei": fake_leis(rng, rows),
        "subtotal": sub * sign, "tax": tax * sign, "total_amount": ((sub + tax) * sign).round(2),
        "currency": [ccy[c] for c in cty], "country": cty,
        "city": rng.choice(["Austin", "London", "Chennai", "Berlin", "Singapore"], rows),
        "transaction_date": [(now - pd.Timedelta(days=int(d))).strftime("%Y-%m-%d") for d in rng.integers(0, 20, rows)],
        "created_at": [(now - pd.Timedelta(days=int(d))).strftime("%Y-%m-%d") for d in rng.integers(0, 20, rows)],
        "status": rng.choice(["SETTLED", "PENDING", "REFUNDED"], rows),
        "source_of_funds": rng.choice(["SALARY", "BUSINESS", "SAVINGS"], rows),
        "card_token": [f"tok_{rng.bytes(8).hex()}" for _ in range(rows)],
        "masked_pan": [f"411111******{rng.integers(1000, 9999)}" for _ in range(rows)],
        "device_id": [f"dev{rng.integers(100, 999)}" for _ in range(rows)],
        "trace_id": [rng.bytes(6).hex() for _ in range(rows)],
        "fraud_score": rng.uniform(0, 1, rows).round(3),
        "gl_code": rng.choice(["4000", "4010", "4020"], rows),
        "retention_expires": (now + pd.Timedelta(days=365 * 5)).strftime("%Y-%m-%d"),
        "consent_basis": rng.choice(["CONTRACT", "CONSENT"], rows),
        "updated_by": rng.choice(["svc_ingest", "svc_recon"], rows),
        "notes": rng.choice(["Recurring supplier payment", "Monthly subscription renewal", "Customer requested refund",
                             "Invoice settled on time"], rows),
    })
    if kind == "risky":
        pans = fake_pans(rng, rows)
        df["pan"] = pans
        df["cvv"] = rng.integers(100, 999, rows).astype(str)
        df.loc[: rows // 10, ["subtotal", "tax", "total_amount"]] = df.loc[: rows // 10, ["subtotal", "tax", "total_amount"]].abs() * -1
        df.loc[: rows // 10, "transaction_type"] = "PURCHASE"
        df.loc[rows // 2:, "transaction_date"] = (now - pd.Timedelta(days=400)).strftime("%d/%m/%Y")
        df.loc[rows - 5:, "transaction_id"] = "TXN100000"
        df["status"] = rng.choice(["Settled", "SETTLED", "pending"], rows)
        df.loc[: rows // 8, "notes"] = [f"Call back customer, SSN {rng.integers(100, 899)}-{rng.integers(10, 99)}-"
                                         f"{rng.integers(1000, 9999)}" for _ in range(rows // 8 + 1)]
        df.loc[rows // 3: rows // 3 + 3, "notes"] = f"Card on file {pans[0]} per phone call"
        df.loc[: rows // 6, "counterparty_lei"] = "5493001KJTIIGC8Y1R99"
    return df
