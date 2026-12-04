"""
FinAUDIT reasoning layer — Phase 2.

Five-node LangGraph pipeline. Verdicts and scores are computed *before* the
graph is entered; no node can write back to them (verdict immutability).

  1. privacy_guardrail   deterministic  pseudonymises sensitive column names
                                        (special-category, credentials) before
                                        anything is sent to a third-party model
  2. metadata_analyst    deterministic  classifies the dataset from concept
                                        evidence (names *and* value detectors)
  3. insights_agent      deterministic  ranks failing rules by weight lost
  4. advisory_agent      LLM            remediation plan as strict JSON; falls
                                        back to deterministic templates
  5. narrative_verifier  deterministic  NEW — mechanically cross-checks the
                                        narrative against the verdict set:
                                        drops steps that cite passing/unknown
                                        rules, injects missing critical
                                        findings, checks numeric claims
"""
import asyncio
import hashlib
import json
import os
import re
import traceback
from typing import List, TypedDict

import requests
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph

from core.vocab import CONCEPTS, matches
from services.scoring import opinion_for

load_dotenv(override=True)

AGENT_MODEL = os.environ.get("FINAUDIT_AGENT_MODEL", "gemini-3-flash-preview")
CHAT_MODEL = os.environ.get("FINAUDIT_CHAT_MODEL", "gemini-3-flash-preview")
PRIORITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


def get_local_key(key_name="GOOGLE_API_KEY"):
    """Read a key from backend/.env (BOM tolerant), falling back to the environment."""
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    try:
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8-sig") as f:
                for line in f:
                    clean = line.strip()
                    if clean.startswith(f"{key_name}="):
                        return clean.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError as e:
        print(f"   ⚠️ [Key Config]: Could not read local .env: {e}")
    return os.environ.get(key_name, "")


def llm_available() -> bool:
    return bool(get_local_key("GOOGLE_API_KEY"))


_llms = {}


def _get_llm(is_chat: bool):
    """Create model clients lazily so the service starts without any key."""
    name = "chat" if is_chat else "agent"
    if name not in _llms:
        from langchain_google_genai import ChatGoogleGenerativeAI
        key = get_local_key("GOOGLE_CHAT_API_KEY") if is_chat else ""
        key = key or get_local_key("GOOGLE_API_KEY")
        _llms[name] = ChatGoogleGenerativeAI(
            model=CHAT_MODEL if is_chat else AGENT_MODEL,
            temperature=0.4 if is_chat else 0.2,
            google_api_key=key,
        )
    return _llms[name]


# ---------------------------------------------------------------------------
# Optional proxy fallback (only when RAPIDAPI_KEY is configured)
# ---------------------------------------------------------------------------
def fallback_gemini_rapidapi(messages: List[BaseMessage]) -> str:
    key = os.environ.get("RAPIDAPI_KEY") or get_local_key("RAPIDAPI_KEY")
    if not key:
        raise RuntimeError("Primary model failed and no RAPIDAPI_KEY fallback is configured")
    contents, system = [], ""
    for msg in messages:
        if isinstance(msg, SystemMessage):
            system += f"{msg.content}\n\n"
        elif isinstance(msg, HumanMessage):
            text = f"System Instruction:\n{system}\n\nUser Question:\n{msg.content}" if system else msg.content
            system = ""
            contents.append({"role": "user", "parts": [{"text": text}]})
        elif isinstance(msg, AIMessage):
            contents.append({"role": "model", "parts": [{"text": msg.content}]})
    resp = requests.post("https://gemini-pro-ai.p.rapidapi.com/", json={"contents": contents},
                         headers={"x-rapidapi-key": key, "x-rapidapi-host": "gemini-pro-ai.p.rapidapi.com",
                                  "Content-Type": "application/json"}, timeout=60)
    resp.raise_for_status()
    answer = resp.json().get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
    if not answer:
        raise ValueError("Empty response from fallback endpoint")
    return answer


def _flatten(response):
    if isinstance(response.content, list):
        response.content = "".join(p.get("text", "") for p in response.content if isinstance(p, dict))
    return response


_RETRYABLE = ("400", "429", "500", "503", "resourceexhausted", "quota", "getaddrinfo", "404",
              "not found", "invalid", "unavailable")


def invoke_llm_with_fallback(messages: List[BaseMessage], is_chat=False):
    try:
        return _flatten(_get_llm(is_chat).invoke(messages))
    except Exception as e:
        print(f"   ❌ [LLM Error]: {type(e).__name__}: {e}")
        if any(x in str(e).lower() for x in _RETRYABLE):
            return AIMessage(content=fallback_gemini_rapidapi(messages))
        raise


async def invoke_llm_with_fallback_async(messages: List[BaseMessage], is_chat=False):
    try:
        return _flatten(await _get_llm(is_chat).ainvoke(messages))
    except Exception as e:
        print(f"   ❌ [LLM Async Error]: {type(e).__name__}: {e}")
        if any(x in str(e).lower() for x in _RETRYABLE):
            loop = asyncio.get_running_loop()
            return AIMessage(content=await loop.run_in_executor(None, fallback_gemini_rapidapi, messages))
        raise


# ---------------------------------------------------------------------------
# Deterministic remediation templates (one per rule id)
# ---------------------------------------------------------------------------
TEMPLATES = {
    "completeness_mandatory_columns": ("Mandatory transaction fields missing", "Add an identifier, an amount and an event timestamp to every extract."),
    "completeness_mandatory_nulls": ("Nulls in mandatory fields", "Enforce NOT NULL on identifier/amount/timestamp at the source and backfill gaps."),
    "completeness_address": ("Incomplete address data", "Populate address fields or document why they are out of scope for this extract."),
    "completeness_kyc_id": ("No dedicated KYC identifier", "Add a verified identity reference (national ID / passport / KYC document id) per customer."),
    "completeness_source_of_funds": ("Source of funds not captured", "Capture originator / source-of-funds attributes for each transfer (FATF R.16)."),
    "completeness_audit_trail": ("No audit trail", "Add created_at / updated_by style audit columns populated by the system of record."),
    "completeness_enhanced_data": ("No device/geo context", "Capture device, IP or session attributes to support fraud analytics."),
    "validity_date_format": ("Non-ISO date formats", "Normalise all dates to ISO-8601 (YYYY-MM-DD) at ingestion."),
    "validity_currency_code": ("Invalid currency codes", "Validate currency against the ISO-4217 list and upper-case codes."),
    "validity_country_code": ("Invalid country codes", "Validate country against ISO-3166 alpha-2 codes."),
    "validity_name_pattern": ("Digits inside personal names", "Add a name-pattern constraint and quarantine rows with digits in name fields."),
    "validity_field_length": ("Over-length text fields", "Apply length limits matching the target schema to prevent truncation."),
    "validity_regex_conformity": ("Malformed email/phone values", "Validate emails/phones with format checks at capture time."),
    "validity_schema_type": ("Monetary values stored as text", "Cast monetary columns to DECIMAL and reject non-numeric input."),
    "accuracy_impossible_date": ("Impossible or future-dated events", "Reject impossible calendar dates and event times later than ingestion time."),
    "accuracy_negative_amounts": ("Negative amounts in unsigned fields", "Move refunds/credits to a signed column or a transaction-type flag; reject negatives elsewhere."),
    "accuracy_arithmetic": ("Totals do not reconcile", "Recompute total = sum(components) and investigate rows that differ."),
    "accuracy_null_clusters": ("Near-empty columns", "Drop or repopulate columns that are more than 90% null."),
    "uniqueness_transaction_id": ("Duplicate transaction IDs", "Enforce a unique constraint on the transaction identifier and de-duplicate."),
    "uniqueness_composite_key": ("Fully duplicated rows", "De-duplicate rows and add an idempotency key to the loader."),
    "uniqueness_primary_key": ("No primary key", "Introduce a unique, non-null surrogate key."),
    "consistency_status_mismatch": ("Inconsistent status labels", "Map status values to a controlled vocabulary (e.g. upper-case enum)."),
    "consistency_currency_country": ("Currency/country mismatch", "Review rows whose currency is not the country's currency; correct or flag cross-border."),
    "consistency_schema_drift": ("Breaking schema drift", "Restore removed/retyped columns or version the schema contract."),
    "timeliness_dataset_age": ("Stale data", "Refresh the extract; the newest event is outside the 30-day SLA."),
    "timeliness_late_ingestion": ("Timestamps in the future", "Fix clock skew / timezone handling in the producing system."),
    "integrity_referential": ("Broken entity references", "Backfill foreign keys and enforce referential constraints."),
    "security_pan_storage": ("Unmasked card numbers stored", "Tokenise or truncate PANs immediately (show first 6 / last 4 at most)."),
    "security_cvv_storage": ("CVV stored", "Delete CVV data now; it must never be stored after authorisation (PCI DSS 3.3)."),
    "security_metadata_only": ("Credentials in dataset", "Remove passwords/secrets from analytic extracts and rotate them."),
    "gdpr_purpose_limitation": ("PII without declared purpose", "Record the processing purpose for each personal-data field (Art. 5(1)(b))."),
    "gdpr_data_minimization": ("Unused personal data", "Stop collecting PII fields that are mostly empty (Art. 5(1)(c))."),
    "gdpr_lawful_basis": ("No lawful basis recorded", "Store consent / contract / legal-basis reference per subject (Art. 6)."),
    "gdpr_storage_limitation": ("No retention attribute", "Add retention / purge-date attributes and an erasure job (Art. 5(1)(e))."),
    "gdpr_access_restriction": ("No access log", "Log who accessed or changed personal data (Art. 30/32)."),
    "gdpr_metadata_analytics": ("Special-category or credential data", "Remove Art. 9 special-category data and credentials from the analytic scope."),
    "visa_data_classification": ("Card data in unlabelled columns", "Label and isolate columns that contain card numbers; restrict their access."),
    "visa_secure_handling": ("Malformed transaction attributes", "Validate amount, ISO currency and timestamp formats before submission."),
    "visa_no_unauthorized_storage": ("Raw PAN stored", "Remove raw PANs from this system; use network tokens."),
    "visa_transaction_completeness": ("Incomplete Visa transaction fields", "Provide amount, currency and transaction date on every record."),
    "visa_fraud_readiness": ("No fraud-signal fields", "Capture AVS/CVV result, risk score or device data."),
    "visa_cross_system_consistency": ("No trace identifier", "Carry a trace/correlation id (STAN/RRN) across systems."),
    "aml_kyc_identifier": ("No customer identity reference", "Link each transaction to a verified KYC identity (FATF R.10)."),
    "aml_address_completeness": ("Insufficient address data", "Capture at least country plus one more address field per customer."),
    "aml_source_of_funds": ("No origin of funds", "Capture source-of-funds / originator information (FATF R.16)."),
    "aml_traceability": ("Transactions not linked to accounts", "Add account / counterparty identifiers for link analysis."),
    "aml_suspicious_patterns": ("Cannot monitor volume/velocity", "Ensure both amount and timestamp are present for monitoring."),
    "aml_audit_trail": ("No transaction history", "Keep an audit history of changes for 5 years (FATF R.11)."),
    "pci_no_cvv": ("CVV stored", "Purge card verification values; storage after authorisation is prohibited."),
    "pci_pan_masking": ("Readable PAN", "Mask or tokenise PAN wherever stored (PCI DSS 3.4)."),
    "pci_restricted_access": ("No access-control attributes", "Add role/ACL or key-id attributes for card-data access."),
    "pci_secure_transmission": ("Transport security not evidenced", "Provide TLS configuration evidence separately; not observable in data."),
    "pci_data_lifecycle": ("No card-data lifecycle", "Add retention/purge attributes for cardholder data."),
    "pci_metadata_processing": ("Track data stored", "Delete magnetic-stripe/track data immediately (PCI DSS 3.3)."),
    "basel_amount_accuracy": ("Negative exposures", "Investigate negative exposure values; separate credits from exposures."),
    "basel_arithmetic_consistency": ("Derived fields do not reconcile", "Reconcile totals with their components before reporting."),
    "basel_referential_integrity": ("Missing entity references", "Backfill counterparty/entity keys (BCBS 239 accuracy)."),
    "basel_duplicate_prevention": ("Duplicate exposures", "De-duplicate exposures and enforce unique keys."),
    "basel_cross_ledger": ("No ledger reconciliation fields", "Add GL code / ledger reference to reconcile with accounting."),
    "basel_timeliness": ("Risk data not timely", "Refresh risk data within the reporting SLA (BCBS 239 P5)."),
}


def _priority(key: str, res: dict) -> str:
    if res.get("kind") == "prohibition":
        return "CRITICAL"
    dim = res.get("dimension", "")
    if dim in {"security", "privacy"}:
        return "CRITICAL" if res.get("weight", 0) >= 5 else "HIGH"
    if dim in {"accuracy", "completeness", "integrity", "uniqueness"} and res.get("weight", 0) >= 4:
        return "HIGH"
    if res.get("weight", 0) <= 1:
        return "LOW"
    return "MEDIUM"


def failing_rules(scores: dict) -> dict:
    return {k: v for k, v in scores.get("rule_results", {}).items()
            if v.get("assessable", True) and not v.get("passed")}


def deterministic_steps(scores: dict, only=None) -> list:
    steps = []
    for key, res in failing_rules(scores).items():
        if only is not None and key not in only:
            continue
        issue, action = TEMPLATES.get(key, (key.replace("_", " ").title(), res.get("details", "")))
        steps.append({"issue": issue, "action": f"{action} Evidence: {res.get('details', '')}",
                      "priority": _priority(key, res), "rule_ids": [key]})
    steps.sort(key=lambda s: PRIORITY_ORDER.get(s["priority"], 9))
    return steps


def deterministic_analysis(scores: dict, standard: str, reason: str) -> dict:
    fails = failing_rules(scores)
    crit = [k for k, v in fails.items() if _priority(k, v) == "CRITICAL"]
    s = scores.get("health_score", 0)
    return {
        "executive_summary": (f"{standard}: score {s}/100 ({opinion_for(s)} opinion) with "
                              f"{len(fails)} failing rule(s), {len(crit)} critical, at "
                              f"{scores.get('coverage', 0)}% rule coverage."),
        "risk_assessment": ("Critical findings: " + ", ".join(crit) + ". These carry direct regulatory "
                            "exposure and should be remediated first.") if crit else
                           ("No critical (prohibition/security) failures. Remaining findings concern data "
                            "quality and governance."),
        "remediation_steps": deterministic_steps(scores),
        "generated_by": "deterministic",
        "note": reason,
    }


# ---------------------------------------------------------------------------
# Graph state and nodes
# ---------------------------------------------------------------------------
class AgentState(TypedDict):
    metadata: dict
    scores: dict
    privacy_check: str
    redactions: dict
    dataset_type: str
    insights: str
    analysis: dict
    compliance_standard: str


def _alias(name: str) -> str:
    return "redacted_" + hashlib.sha256(name.encode()).hexdigest()[:6]


def privacy_guardrail(state: AgentState):
    cols = state["metadata"].get("columns", {})
    sensitive = [c for c in cols if matches(c, CONCEPTS["special_category"]) or matches(c, CONCEPTS["credential"])]
    redactions = {c: _alias(c) for c in sensitive}
    msg = (f"{len(sensitive)} sensitive column name(s) pseudonymised before model access."
           if sensitive else "Metadata approved. No sensitive schema names found.")
    print(f"🔹 [Privacy Guardrail]: {msg}")
    return {"privacy_check": msg, "redactions": redactions}


def metadata_analyst(state: AgentState):
    from core.rules_engine import RulesEngine
    eng = RulesEngine(state["metadata"])
    has = lambda c: bool(eng.resolve(c)[0])  # noqa: E731
    if eng.by_value("pan") or eng.by_name("pan") or eng.by_name("cvv"):
        ctx = "Cardholder / Payment Card Data"
    elif has("kyc_strict") and (eng.by_name("address") or eng.by_name("pii")):
        ctx = "KYC / Identity Data"
    elif has("amount") and has("temporal") and eng.by_name("ledger"):
        ctx = "Financial Ledger"
    elif has("amount") and has("temporal"):
        ctx = "Financial Transaction Data"
    else:
        ctx = "General Financial Data"
    print(f"🔹 [Metadata Analyst]: {ctx}")
    return {"dataset_type": ctx}


def insights_agent(state: AgentState):
    scores = state["scores"]
    fails = failing_rules(scores)
    ranked = sorted(fails.items(), key=lambda kv: kv[1]["weight"] * (100 - (kv[1]["score"] or 0)), reverse=True)
    top = ", ".join(f"{k} (-{round(v['weight'] * (100 - (v['score'] or 0)) / 100, 1)} pts)" for k, v in ranked[:5])
    weak = [k for k, v in scores.get("dimension_scores", {}).items() if v is not None and v < 80]
    insight = (f"Score {scores.get('health_score')}/100 at {scores.get('coverage')}% coverage. "
               + (f"Largest losses: {top}. " if top else "No failing rules. ")
               + (f"Weak dimensions: {', '.join(weak)}." if weak else ""))
    return {"insights": insight}


def _redact_text(text: str, redactions: dict) -> str:
    for real, alias in redactions.items():
        text = text.replace(real, alias)
    return text


def advisory_agent(state: AgentState):
    scores, standard = state["scores"], state.get("compliance_standard", "General Transaction")
    if not llm_available():
        return {"analysis": deterministic_analysis(scores, standard, "No GOOGLE_API_KEY configured; "
                                                   "deterministic remediation plan used.")}
    fails = failing_rules(scores)
    red = state.get("redactions", {})
    failing_view = {k: {"score": v["score"], "weight": v["weight"], "dimension": v["dimension"],
                        "kind": v["kind"], "details": _redact_text(v["details"], red)} for k, v in fails.items()}
    system_prompt = f"""You are an expert financial compliance advisor.
Compliance standard: {standard}
Dataset context: {state['dataset_type']}
Deterministic insights: {_redact_text(state['insights'], red)}

The scores and verdicts below were computed by a deterministic rules engine and are FINAL.
Do not restate different numbers. Do not claim any rule passed or failed unless it appears below.

Priority: CRITICAL = security/PII/prohibited storage; HIGH = financial inaccuracy, missing required
fields; MEDIUM = hygiene/consistency; LOW = optimisation.

Return strictly valid JSON:
{{"executive_summary": "one sentence on {standard} adherence",
  "risk_assessment": "short paragraph",
  "remediation_steps": [{{"issue": "...", "action": "specific fix", "priority": "CRITICAL|HIGH|MEDIUM|LOW",
                          "rule_ids": ["exact failing rule id(s) this step fixes"]}}]}}
Sort steps CRITICAL first. Every step MUST cite at least one failing rule id."""
    user = (f"Overall score: {scores.get('health_score')}/100 (coverage {scores.get('coverage')}%)\n"
            f"Dimension scores: {json.dumps(scores.get('dimension_scores', {}))}\n"
            f"Failing rules: {json.dumps(failing_view, indent=1)}")
    try:
        resp = invoke_llm_with_fallback([SystemMessage(content=system_prompt), HumanMessage(content=user)])
        content = resp.content.replace("```json", "").replace("```", "").strip()
        m = re.search(r"\{.*\}", content, re.S)
        analysis = json.loads(m.group(0) if m else content)
        analysis["generated_by"] = "llm"
        # restore real column names for the (local) user
        txt = json.dumps(analysis)
        for real, alias in red.items():
            txt = txt.replace(alias, real)
        return {"analysis": json.loads(txt)}
    except Exception as e:
        traceback.print_exc()
        return {"analysis": deterministic_analysis(scores, standard, f"Model unavailable ({type(e).__name__}); "
                                                   "deterministic remediation plan used.")}


_SCORE_CLAIM = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:/\s*100|%|\s*out of 100)", re.I)


def narrative_verifier(state: AgentState):
    """Mechanical grounding of the narrative against the verdict set V."""
    analysis = dict(state["analysis"])
    scores = state["scores"]
    rules = scores.get("rule_results", {})
    fails = failing_rules(scores)
    kept, dropped, ungrounded = [], [], 0
    for step in analysis.get("remediation_steps", []) or []:
        ids = [i for i in (step.get("rule_ids") or []) if isinstance(i, str)]
        bad = [i for i in ids if i not in fails]
        good = [i for i in ids if i in fails]
        if ids and not good:
            dropped.append({"issue": step.get("issue"), "cited": ids,
                            "reason": "cites rules that passed or do not exist"})
            continue
        step = {**step, "rule_ids": good, "grounded": bool(good),
                "source": step.get("source") or ("deterministic" if analysis.get("generated_by") == "deterministic" else "llm")}
        if bad:
            step["removed_citations"] = bad
        if not good:
            ungrounded += 1
        if step.get("priority") not in PRIORITY_ORDER:
            step["priority"] = "MEDIUM"
        kept.append(step)

    cited = {i for s in kept for i in s.get("rule_ids", [])}
    must = [k for k, v in fails.items() if _priority(k, v) == "CRITICAL" and k not in cited]
    injected = deterministic_steps(scores, only=set(must))
    for s in injected:
        s.update({"source": "verifier", "grounded": True})
    kept = injected + kept
    kept.sort(key=lambda s: PRIORITY_ORDER.get(s.get("priority"), 9))

    # numeric claims in prose must match the computed score (±0.5) or a dimension/rule score
    allowed = {round(float(scores.get("health_score") or 0), 1), round(float(scores.get("binary_score") or 0), 1),
               round(float(scores.get("coverage") or 0), 1)}
    allowed |= {round(float(v), 1) for v in (scores.get("dimension_scores") or {}).values() if v is not None}
    allowed |= {round(float(v["score"]), 1) for v in rules.values() if v.get("score") is not None}
    prose = f"{analysis.get('executive_summary', '')} {analysis.get('risk_assessment', '')}"
    bad_numbers = [c for c in _SCORE_CLAIM.findall(prose)
                   if not any(abs(float(c) - a) <= 0.5 for a in allowed)]
    passing_named = [k for k in rules if k in prose and rules[k].get("passed")
                     and re.search(rf"{k}[^.]*\b(fail|violat|missing)", prose, re.I)]

    analysis["remediation_steps"] = kept
    analysis["grounding"] = {
        "verified": not dropped and not bad_numbers and not passing_named,
        "steps_checked": len(kept) - len(injected) + len(dropped),
        "steps_dropped": dropped,
        "critical_injected": [s["rule_ids"][0] for s in injected],
        "ungrounded_steps": ungrounded,
        "unsupported_numbers": bad_numbers,
        "contradicted_rules": passing_named,
        "failing_rules_covered": round(len(cited | set(must)) / max(len(fails), 1) * 100, 1),
    }
    analysis["opinion"] = opinion_for(scores.get("health_score"))
    print(f"🔹 [Narrative Verifier]: {analysis['grounding']}")
    return {"analysis": analysis}


workflow = StateGraph(AgentState)
for _name, _fn in (("privacy_guardrail", privacy_guardrail), ("metadata_analyst", metadata_analyst),
                   ("insights_agent", insights_agent), ("advisory_agent", advisory_agent),
                   ("narrative_verifier", narrative_verifier)):
    workflow.add_node(_name, _fn)
workflow.set_entry_point("privacy_guardrail")
workflow.add_edge("privacy_guardrail", "metadata_analyst")
workflow.add_edge("metadata_analyst", "insights_agent")
workflow.add_edge("insights_agent", "advisory_agent")
workflow.add_edge("advisory_agent", "narrative_verifier")
workflow.add_edge("narrative_verifier", END)
app = workflow.compile()


async def run_advisory_agent(scores: dict, metadata: dict, standard: str = "General Transaction") -> dict:
    state = {"scores": scores, "metadata": metadata, "privacy_check": "", "redactions": {},
             "dataset_type": "", "insights": "", "analysis": {}, "compliance_standard": standard}
    result = await app.ainvoke(state)
    analysis = result["analysis"]
    analysis["dataset_type"] = result["dataset_type"]
    analysis["privacy_check"] = result["privacy_check"]
    analysis["pipeline"] = ["privacy_guardrail", "metadata_analyst", "insights_agent",
                            "advisory_agent", "narrative_verifier"]
    return analysis


# ---------------------------------------------------------------------------
# Independent-auditor chat
# ---------------------------------------------------------------------------
async def chat_about_dataset(question: str, context: dict, history: list | None = None) -> str:
    scores = context.get("scores", {})
    metadata = context.get("metadata", {})
    analysis = context.get("analysis", {})
    cols = list(metadata.get("columns", {}).keys())
    red = {c: _alias(c) for c in cols if matches(c, CONCEPTS["special_category"]) or matches(c, CONCEPTS["credential"])}
    data = {
        "standard": context.get("standard", "General Transaction"),
        "health_score": scores.get("health_score"),
        "binary_score": scores.get("binary_score"),
        "coverage": scores.get("coverage"),
        "opinion": opinion_for(scores.get("health_score")),
        "rows": metadata.get("total_rows"), "columns": [red.get(c, c) for c in cols],
        "dimension_scores": scores.get("dimension_scores", {}),
        "rule_results": {k: {x: v.get(x) for x in ("passed", "assessable", "score", "weight", "dimension", "details")}
                         for k, v in scores.get("rule_results", {}).items()},
        "remediation": analysis.get("remediation_steps", []),
        "grounding": analysis.get("grounding", {}),
    }
    ctx = _redact_text(json.dumps(data, indent=1), red)
    if not llm_available():
        fails = failing_rules(scores)
        return (f"**Offline auditor mode** (no model key configured).\n\n"
                f"- Score: **{data['health_score']}/100** ({data['opinion']} opinion), coverage {data['coverage']}%\n"
                f"- Failing rules ({len(fails)}): " + (", ".join(f"`{k}`" for k in fails) or "none"))
    system = """You are the FinAUDIT Independent Auditor. Answer strictly from the Context JSON.
Scores and verdicts are computed by deterministic code and are final; never invent numbers.
If a rule is "assessable": false, say it could not be evaluated from metadata rather than calling it passed.
Use Markdown (bold, lists, tables). Opinion bands: Unqualified >= 90, Qualified 70-90, Adverse < 70."""
    msgs = [SystemMessage(content=system)]
    for turn in (history or [])[-6:]:
        if turn.get("role") == "user":
            msgs.append(HumanMessage(content=str(turn.get("text", ""))[:2000]))
        elif turn.get("role") == "assistant":
            msgs.append(AIMessage(content=str(turn.get("text", ""))[:2000]))
    msgs.append(HumanMessage(content=f"Context JSON:\n{ctx}\n\nQuestion: {question}"))
    try:
        resp = await invoke_llm_with_fallback_async(msgs, is_chat=True)
        out = resp.content
        for real, alias in red.items():
            out = out.replace(alias, real)
        return out
    except Exception as e:
        return f"Auditor error: {e}"
