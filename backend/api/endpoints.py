"""FinAUDIT HTTP API — Phase 2."""
import io
import time

import numpy as np
import pandas as pd
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ai.agent import chat_about_dataset, llm_available, run_advisory_agent
from core.rules_engine import STANDARDS, RulesEngine, resolve_standard
from services.drift import compute_drift
from services.ingestion import MAX_UPLOAD_MB, load_data, profile_dataset
from services.provenance import provenance_service
from services.scoring import calculate_scores, opinion_for

router = APIRouter()


def _matrix(metadata: dict) -> dict:
    eng = RulesEngine(metadata)
    out = {}
    for std in STANDARDS:
        sc = calculate_scores(eng.run_compliance(std))
        out[std] = {k: sc[k] for k in ("overall_score", "binary_score", "legacy_score", "coverage", "rule_counts")}
        out[std]["opinion"] = opinion_for(sc["overall_score"])
    return out


async def _evaluate(filename, metadata, standard, baseline=None):
    t0 = time.perf_counter()
    engine = RulesEngine(metadata, baseline=baseline)
    rules = engine.run_compliance(standard)
    scores = calculate_scores(rules)
    engine_ms = round((time.perf_counter() - t0) * 1000, 3)
    try:
        analysis = await run_advisory_agent(scores, metadata, standard)
    except Exception as e:  # final guard: narrative can fail, the audit cannot
        from ai.agent import deterministic_analysis
        analysis = deterministic_analysis(scores, standard, f"Agent pipeline error: {e}")
    record = provenance_service.build_record(filename, standard, scores, metadata, analysis)
    return {
        "filename": filename,
        "standard": standard,
        "metadata": metadata,
        "scores": scores,
        "opinion": opinion_for(scores["health_score"]),
        "analysis": analysis,
        "matrix": _matrix(metadata),
        "column_map": engine.column_map(),
        "baseline_used": bool(baseline),
        "timings": {"engine_ms": engine_ms},
        "provenance": provenance_service.sign_record(record),
    }


@router.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0", "llm": llm_available(),
            "max_upload_mb": MAX_UPLOAD_MB, "key_id": provenance_service.key_id(),
            "key_source": provenance_service.key_source, "standards": STANDARDS}


@router.post("/analyze")
async def analyze_data(file: UploadFile = File(...), standard: str = Form("General Transaction"),
                       privacy_mode: str = Form("standard")):
    t0 = time.perf_counter()
    df = await load_data(file)
    try:
        metadata = profile_dataset(df, privacy_mode=privacy_mode)
    finally:
        del df  # the privacy boundary: raw rows end here
    profile_ms = round((time.perf_counter() - t0) * 1000, 2)
    result = await _evaluate(file.filename, metadata, resolve_standard(standard))
    result["timings"]["profile_ms"] = profile_ms
    return result


class ReEvaluateRequest(BaseModel):
    metadata: dict
    standard: str = "General Transaction"
    filename: str = "dataset"
    baseline: dict | None = None


@router.post("/analyze/re-evaluate")
async def re_evaluate(req: ReEvaluateRequest):
    return await _evaluate(req.filename, req.metadata, resolve_standard(req.standard), req.baseline)


class MetadataRequest(BaseModel):
    metadata: dict


@router.post("/analyze/matrix")
def matrix(req: MetadataRequest):
    return _matrix(req.metadata)


class DriftRequest(BaseModel):
    baseline: dict
    current: dict


@router.post("/drift")
def drift(req: DriftRequest):
    return compute_drift(req.baseline, req.current)


@router.get("/rules")
def rule_catalogue():
    """Every rule, its dimension, weight and kind — evaluated on an empty profile."""
    eng = RulesEngine({"total_rows": 0, "columns": {}})
    out = {}
    for std in STANDARDS:
        out[std] = [{"id": k, "dimension": v["dimension"], "weight": v["weight"], "kind": v["kind"]}
                    for k, v in eng.run_compliance(std).items()]
    return out


class ChatRequest(BaseModel):
    question: str = Field(..., max_length=4000)
    context: dict
    history: list = []


@router.post("/chat")
async def chat(req: ChatRequest):
    return {"response": await chat_about_dataset(req.question, req.context, req.history)}


@router.get("/public-key")
def public_key():
    return {"algorithm": "RSA-PSS-SHA256", "key_id": provenance_service.key_id(),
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


@router.get("/sample-dataset")
def sample_dataset(kind: str = "governed", rows: int = 500):
    """Synthetic demo data (no real persons) for trying the app."""
    rows = max(20, min(rows, 5000))
    rng = np.random.default_rng(7)
    now = pd.Timestamp.now().normalize()
    countries = np.array(["US", "GB", "IN", "DE", "SG"])
    ccy = {"US": "USD", "GB": "GBP", "IN": "INR", "DE": "EUR", "SG": "SGD"}
    cty = rng.choice(countries, rows)
    sub = rng.uniform(5, 900, rows).round(2)
    tax = (sub * 0.08).round(2)
    df = pd.DataFrame({
        "transaction_id": [f"TXN{100000 + i}" for i in range(rows)],
        "customer_id": [f"C{rng.integers(1000, 9999)}" for _ in range(rows)],
        "kyc_document_id": [f"KYC{rng.integers(10**6, 10**7)}" for _ in range(rows)],
        "account_id": [f"AC{rng.integers(10**5, 10**6)}" for _ in range(rows)],
        "subtotal": sub, "tax": tax, "total_amount": (sub + tax).round(2),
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
    })
    if kind == "risky":
        df["pan"] = ["4111111111111111", "5500000000000004", "4012888888881881", "378282246310005"] * (rows // 4) + \
                    ["4111111111111111"] * (rows % 4)
        df["cvv"] = rng.integers(100, 999, rows).astype(str)
        df.loc[: rows // 10, "total_amount"] *= -1
        df.loc[rows // 2:, "transaction_date"] = (now - pd.Timedelta(days=400)).strftime("%d/%m/%Y")
        df.loc[rows - 5:, "transaction_id"] = "TXN100000"
        df["status"] = rng.choice(["Settled", "SETTLED", "pending"], rows)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="finaudit_sample_{kind}.csv"'})
