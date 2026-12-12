"""
FinAUDIT reasoning layer — Phase 2.1.

Seven-node LangGraph pipeline. Verdicts and scores are computed *before* the
graph is entered and no node can write back to them (verdict immutability).

  1. privacy_guardrail     deterministic  pseudonymise sensitive column names before any model call
  2. metadata_analyst      deterministic  classify the dataset from name + value evidence
  3. insights_agent        deterministic  rank failing rules by points lost
  4. regulatory_retriever  deterministic  BM25 over the clause corpus -> citations per failing rule
  5. advisory_agent        LLM (reasoning model) structured output validated by Pydantic;
                                          deterministic templates when no model is available
  6. narrative_verifier    deterministic  drop steps citing passing rules, reject invented clause ids,
                                          inject missing critical findings, check numeric claims
  7. remediation_codegen   deterministic  executable SQL, Great Expectations suite, dbt tests

Split-model routing: FINAUDIT_REASONING_MODEL for the advisory node,
FINAUDIT_FAST_MODEL for chat and schema-mapping suggestions.
"""
import asyncio
import hashlib
import json
import os
import re
import traceback
from typing import List, Literal, TypedDict

import requests
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

from ai import retrieval
from ai.templates import TEMPLATES
from core.vocab import CONCEPTS, matches
from services.scoring import opinion_for

load_dotenv(override=True)

REASONING_MODEL = os.environ.get("FINAUDIT_REASONING_MODEL", os.environ.get("FINAUDIT_AGENT_MODEL", "gemini-3.1-pro-preview"))
FAST_MODEL = os.environ.get("FINAUDIT_FAST_MODEL", os.environ.get("FINAUDIT_CHAT_MODEL", "gemini-3-flash-preview"))
PRIORITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
PIPELINE = ["privacy_guardrail", "metadata_analyst", "insights_agent", "regulatory_retriever",
            "advisory_agent", "narrative_verifier", "remediation_codegen"]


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


def _get_llm(role: str):
    """role: 'reasoning' (advisory) or 'fast' (chat, schema mapping). Created lazily."""
    if role not in _llms:
        from langchain_google_genai import ChatGoogleGenerativeAI
        key = (get_local_key("GOOGLE_CHAT_API_KEY") if role == "fast" else "") or get_local_key("GOOGLE_API_KEY")
        _llms[role] = ChatGoogleGenerativeAI(model=REASONING_MODEL if role == "reasoning" else FAST_MODEL,
                                             temperature=0.2 if role == "reasoning" else 0.4, google_api_key=key)
    return _llms[role]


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


def invoke_llm_with_fallback(messages: List[BaseMessage], role="reasoning"):
    try:
        return _flatten(_get_llm(role).invoke(messages))
    except Exception as e:
        print(f"   ❌ [LLM Error]: {type(e).__name__}: {e}")
        if role == "reasoning":
            try:  # reasoning model unavailable -> fast model
                return _flatten(_get_llm("fast").invoke(messages))
            except Exception:
                pass
        if any(x in str(e).lower() for x in _RETRYABLE):
            return AIMessage(content=fallback_gemini_rapidapi(messages))
        raise


async def invoke_llm_with_fallback_async(messages: List[BaseMessage], role="fast"):
    try:
        return _flatten(await _get_llm(role).ainvoke(messages))
    except Exception as e:
        print(f"   ❌ [LLM Async Error]: {type(e).__name__}: {e}")
        if any(x in str(e).lower() for x in _RETRYABLE):
            loop = asyncio.get_running_loop()
            return AIMessage(content=await loop.run_in_executor(None, fallback_gemini_rapidapi, messages))
        raise


# ---------------------------------------------------------------------------
# Structured output schema (validated; replaces free-form JSON parsing)
# ---------------------------------------------------------------------------
class RemediationStep(BaseModel):
    issue: str = Field(description="short title of the problem")
    action: str = Field(description="specific fix")
    priority: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    rule_ids: List[str] = Field(description="exact failing rule ids this step fixes")
    citations: List[str] = Field(default_factory=list, description="clause ids from the provided list only")


class RemediationPlan(BaseModel):
    executive_summary: str
    risk_assessment: str
    remediation_steps: List[RemediationStep]


# ---------------------------------------------------------------------------
# Deterministic remediation
# ---------------------------------------------------------------------------
def _priority(key: str, res: dict) -> str:
    sev = res.get("severity")
    if sev == "blocker" or res.get("kind") == "prohibition":
        return "CRITICAL"
    if sev == "critical":
        return "CRITICAL"
    dim = res.get("dimension", "")
    if dim in {"security", "privacy"}:
        return "HIGH"
    if dim in {"accuracy", "completeness", "integrity", "uniqueness"} and res.get("weight", 0) >= 4:
        return "HIGH"
    if res.get("weight", 0) <= 1:
        return "LOW"
    return "MEDIUM"


def failing_rules(scores: dict) -> dict:
    return {k: v for k, v in scores.get("rule_results", {}).items()
            if v.get("assessable", True) and not v.get("passed")}


def deterministic_steps(scores: dict, citations: dict | None = None, only=None) -> list:
    steps = []
    for key, res in failing_rules(scores).items():
        if only is not None and key not in only:
            continue
        issue, action = TEMPLATES.get(key, (key.replace("_", " ").title(), res.get("details", "")))
        steps.append({"issue": issue, "action": f"{action} Evidence: {res.get('details', '')}",
                      "priority": _priority(key, res), "rule_ids": [key],
                      "citations": [c["id"] for c in (citations or {}).get(key, [])]})
    steps.sort(key=lambda s: PRIORITY_ORDER.get(s["priority"], 9))
    return steps


def deterministic_analysis(scores: dict, standard: str, reason: str, citations: dict | None = None) -> dict:
    fails = failing_rules(scores)
    crit = [k for k, v in fails.items() if _priority(k, v) == "CRITICAL"]
    s = scores.get("health_score", 0)
    op = opinion_for(s, scores.get("blockers"))
    return {
        "executive_summary": (f"{standard}: score {s}/100 ({op} opinion) with {len(fails)} failing rule(s), "
                              f"{len(crit)} critical, at {scores.get('coverage', 0)}% rule coverage."),
        "risk_assessment": ("Critical findings: " + ", ".join(crit) + ". These carry direct regulatory "
                            "exposure and should be remediated first.") if crit else
                           ("No critical (prohibition/security) failures. Remaining findings concern data "
                            "quality and governance."),
        "remediation_steps": deterministic_steps(scores, citations),
        "generated_by": "deterministic",
        "note": reason,
    }


# ---------------------------------------------------------------------------
# Graph state and nodes
# ---------------------------------------------------------------------------
class AgentState(TypedDict):
    metadata: dict
    scores: dict
    column_map: dict
    privacy_check: str
    redactions: dict
    dataset_type: str
    insights: str
    citations: dict
    analysis: dict
    artifacts: dict
    compliance_standard: str


def _alias(name: str) -> str:
    return "redacted_" + hashlib.sha256(name.encode()).hexdigest()[:6]


def privacy_guardrail(state: AgentState):
    cols = state["metadata"].get("columns", {})
    sensitive = [c for c in cols if matches(c, CONCEPTS["special_category"]) or matches(c, CONCEPTS["credential"])]
    redactions = {c: _alias(c) for c in sensitive}
    msg = (f"{len(sensitive)} sensitive column name(s) pseudonymised before model access."
           if sensitive else "Metadata approved. No sensitive schema names found.")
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
    return {"dataset_type": ctx}


def insights_agent(state: AgentState):
    scores = state["scores"]
    fails = failing_rules(scores)
    ranked = sorted(fails.items(), key=lambda kv: kv[1]["weight"] * (100 - (kv[1]["score"] or 0)), reverse=True)
    top = ", ".join(f"{k} (-{round(v['weight'] * (100 - (v['score'] or 0)) / 100, 1)} pts)" for k, v in ranked[:5])
    weak = [k for k, v in scores.get("dimension_scores", {}).items() if v is not None and v < 80]
    blk = scores.get("blockers") or []
    insight = (f"Score {scores.get('health_score')}/100 at {scores.get('coverage')}% coverage. "
               + (f"Blockers: {', '.join(blk)}. " if blk else "")
               + (f"Largest losses: {top}. " if top else "No failing rules. ")
               + (f"Weak dimensions: {', '.join(weak)}." if weak else ""))
    return {"insights": insight}


def regulatory_retriever(state: AgentState):
    std = state.get("compliance_standard", "General Transaction")
    cites = {k: retrieval.citations_for_rule(k, v, std) for k, v in failing_rules(state["scores"]).items()}
    return {"citations": cites}


def _redact_text(text: str, redactions: dict) -> str:
    for real, alias in redactions.items():
        text = text.replace(real, alias)
    return text


def advisory_agent(state: AgentState):
    scores, standard = state["scores"], state.get("compliance_standard", "General Transaction")
    cites = state.get("citations", {})
    if not llm_available():
        return {"analysis": deterministic_analysis(scores, standard, "No GOOGLE_API_KEY configured; "
                                                   "deterministic remediation plan used.", cites)}
    fails = failing_rules(scores)
    red = state.get("redactions", {})
    failing_view = {k: {"score": v["score"], "weight": v["weight"], "dimension": v["dimension"],
                        "severity": v.get("severity"), "details": _redact_text(v["details"], red),
                        "clauses": [c["id"] for c in cites.get(k, [])]} for k, v in fails.items()}
    clause_text = {c["id"]: c["summary"] for cs in cites.values() for c in cs}
    system_prompt = f"""You are an expert financial compliance advisor.
Compliance standard: {standard}
Dataset context: {state['dataset_type']}
Deterministic insights: {_redact_text(state['insights'], red)}

The scores and verdicts below were computed by a deterministic rules engine and are FINAL.
Do not restate different numbers. Do not claim any rule passed or failed unless it appears below.
Cite ONLY clause ids from the 'Clauses' list; never invent a regulation or clause number.
Priority: CRITICAL = prohibited storage, security/PII; HIGH = financial inaccuracy, missing required
fields; MEDIUM = hygiene/consistency; LOW = optimisation. Every step must cite at least one failing rule id."""
    user = (f"Overall score: {scores.get('health_score')}/100 (coverage {scores.get('coverage')}%), "
            f"blockers: {scores.get('blockers') or 'none'}\n"
            f"Dimension scores: {json.dumps(scores.get('dimension_scores', {}))}\n"
            f"Failing rules: {json.dumps(failing_view, indent=1)}\n"
            f"Clauses (paraphrased): {json.dumps(clause_text, indent=1)}")
    msgs = [SystemMessage(content=system_prompt), HumanMessage(content=user)]
    try:
        try:
            plan = _get_llm("reasoning").with_structured_output(RemediationPlan).invoke(msgs)
            analysis = plan.model_dump()
            analysis["output_mode"] = "structured"
        except Exception as e:  # structured output unsupported/failed -> validated JSON parse
            print(f"   ⚠️ [Advisory]: structured output failed ({type(e).__name__}); parsing JSON")
            resp = invoke_llm_with_fallback(msgs + [HumanMessage(content="Reply with JSON only matching: "
                                                    + json.dumps(RemediationPlan.model_json_schema()))])
            content = resp.content.replace("```json", "").replace("```", "").strip()
            m = re.search(r"\{.*\}", content, re.S)
            analysis = RemediationPlan.model_validate_json(m.group(0) if m else content).model_dump()
            analysis["output_mode"] = "json-validated"
        analysis["generated_by"] = "llm"
        analysis["model"] = REASONING_MODEL
        txt = json.dumps(analysis)
        for real, alias in red.items():
            txt = txt.replace(alias, real)
        return {"analysis": json.loads(txt)}
    except Exception as e:
        traceback.print_exc()
        return {"analysis": deterministic_analysis(scores, standard, f"Model unavailable ({type(e).__name__}); "
                                                   "deterministic remediation plan used.", cites)}


_SCORE_CLAIM = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:/\s*100|%|\s*out of 100)", re.I)


def narrative_verifier(state: AgentState):
    """Mechanical grounding of the narrative against the verdict set V and the clause corpus."""
    analysis = dict(state["analysis"])
    scores = state["scores"]
    rules = scores.get("rule_results", {})
    fails = failing_rules(scores)
    cites = state.get("citations", {})
    known = retrieval.known_ids()
    kept, dropped, ungrounded, bad_cites = [], [], 0, []
    for step in analysis.get("remediation_steps", []) or []:
        ids = [i for i in (step.get("rule_ids") or []) if isinstance(i, str)]
        bad = [i for i in ids if i not in fails]
        good = [i for i in ids if i in fails]
        if ids and not good:
            dropped.append({"issue": step.get("issue"), "cited": ids,
                            "reason": "cites rules that passed or do not exist"})
            continue
        cited = [c for c in (step.get("citations") or []) if isinstance(c, str)]
        invented = [c for c in cited if c not in known]
        bad_cites += invented
        valid = [c for c in cited if c in known]
        if not valid:  # ground it with the retriever's clauses for its rules
            valid = list(dict.fromkeys(c["id"] for r in good for c in cites.get(r, [])))
        step = {**step, "rule_ids": good, "citations": valid, "grounded": bool(good),
                "source": step.get("source") or ("deterministic" if analysis.get("generated_by") == "deterministic" else "llm")}
        if bad:
            step["removed_citations"] = bad
        if invented:
            step["removed_clauses"] = invented
        if not good:
            ungrounded += 1
        if step.get("priority") not in PRIORITY_ORDER:
            step["priority"] = "MEDIUM"
        kept.append(step)

    cited_rules = {i for s in kept for i in s.get("rule_ids", [])}
    must = [k for k, v in fails.items() if _priority(k, v) == "CRITICAL" and k not in cited_rules]
    injected = deterministic_steps(scores, cites, only=set(must))
    for s in injected:
        s.update({"source": "verifier", "grounded": True})
    kept = injected + kept
    kept.sort(key=lambda s: PRIORITY_ORDER.get(s.get("priority"), 9))

    allowed = {round(float(scores.get("health_score") or 0), 1), round(float(scores.get("binary_score") or 0), 1),
               round(float(scores.get("coverage") or 0), 1)}
    allowed |= {round(float(v), 1) for v in (scores.get("dimension_scores") or {}).values() if v is not None}
    allowed |= {round(float(v["score"]), 1) for v in rules.values() if v.get("score") is not None}
    prose = f"{analysis.get('executive_summary', '')} {analysis.get('risk_assessment', '')}"
    bad_numbers = [c for c in _SCORE_CLAIM.findall(prose) if not any(abs(float(c) - a) <= 0.5 for a in allowed)]
    passing_named = [k for k in rules if k in prose and rules[k].get("passed")
                     and re.search(rf"{k}[^.]*\b(fail|violat|missing)", prose, re.I)]

    analysis["remediation_steps"] = kept
    analysis["citations"] = {k: v for k, v in cites.items()}
    analysis["clause_notice"] = retrieval.notice()
    analysis["grounding"] = {
        "verified": not dropped and not bad_numbers and not passing_named and not bad_cites,
        "steps_checked": len(kept) - len(injected) + len(dropped),
        "steps_dropped": dropped,
        "critical_injected": [s["rule_ids"][0] for s in injected],
        "ungrounded_steps": ungrounded,
        "unsupported_numbers": bad_numbers,
        "contradicted_rules": passing_named,
        "invented_clauses": sorted(set(bad_cites)),
        "failing_rules_covered": round(len(cited_rules | set(must)) / max(len(fails), 1) * 100, 1),
    }
    analysis["opinion"] = opinion_for(scores.get("health_score"), scores.get("blockers"))
    return {"analysis": analysis}


def remediation_codegen(state: AgentState):
    from services.remediation import build_artifacts
    return {"artifacts": build_artifacts(state["scores"].get("rule_results", {}), state.get("column_map") or {},
                                         state["metadata"], state.get("compliance_standard", "General Transaction"))}


workflow = StateGraph(AgentState)
for _name, _fn in (("privacy_guardrail", privacy_guardrail), ("metadata_analyst", metadata_analyst),
                   ("insights_agent", insights_agent), ("regulatory_retriever", regulatory_retriever),
                   ("advisory_agent", advisory_agent), ("narrative_verifier", narrative_verifier),
                   ("remediation_codegen", remediation_codegen)):
    workflow.add_node(_name, _fn)
workflow.set_entry_point(PIPELINE[0])
for a, b in zip(PIPELINE, PIPELINE[1:]):
    workflow.add_edge(a, b)
workflow.add_edge(PIPELINE[-1], END)
app = workflow.compile()


async def run_advisory_agent(scores: dict, metadata: dict, standard: str = "General Transaction",
                             column_map: dict | None = None) -> tuple:
    state = {"scores": scores, "metadata": metadata, "column_map": column_map or {}, "privacy_check": "",
             "redactions": {}, "dataset_type": "", "insights": "", "citations": {}, "analysis": {},
             "artifacts": {}, "compliance_standard": standard}
    result = await app.ainvoke(state)
    analysis = result["analysis"]
    analysis.update({"dataset_type": result["dataset_type"], "privacy_check": result["privacy_check"],
                     "pipeline": PIPELINE, "models": {"reasoning": REASONING_MODEL, "fast": FAST_MODEL}})
    return analysis, result["artifacts"]


# ---------------------------------------------------------------------------
# Human-in-the-loop semantic schema mapping
# ---------------------------------------------------------------------------
MAPPABLE = ["identifier", "transaction_id", "amount", "temporal", "currency", "country", "address", "kyc_strict",
            "pii", "source_of_funds", "account_link", "audit", "consent", "retention", "status", "lei", "free_text",
            "txn_type", "ledger", "trace", "fraud", "pan", "cvv"]


def _stat_summary(s: dict) -> dict:
    keys = ("dtype", "null_percentage", "unique_count", "is_numeric", "fractional_percentage", "negative_count",
            "date_like_match_percentage", "iso4217_valid_percentage", "iso3166_valid_percentage",
            "email_match_percentage", "pan_luhn_match_percentage", "lei_valid_percentage", "mean_length",
            "whitespace_percentage", "max_length", "label_variant_count", "mean_entropy")
    return {k: s[k] for k in keys if k in s}


def heuristic_mappings(metadata: dict, column_map: dict) -> list:
    """Deterministic suggestions from value statistics (used without a model and as the model's prior)."""
    n = max(metadata.get("total_rows", 1), 1)
    out = []
    for c, s in metadata.get("columns", {}).items():
        if (column_map.get(c) or {}).get("concepts"):
            continue
        guess, conf, why = None, 0.0, ""
        if s.get("pan_luhn_match_percentage", 0) >= 50:
            guess, conf, why = "pan", 0.95, "Luhn-valid card numbers"
        elif s.get("lei_valid_percentage", 0) >= 80:
            guess, conf, why = "lei", 0.9, "valid ISO 17442 check digits"
        elif s.get("date_like_match_percentage", 0) >= 80:
            guess, conf, why = "temporal", 0.85, "parseable dates"
        elif s.get("iso4217_valid_percentage", 0) >= 95:
            guess, conf, why = "currency", 0.85, "ISO-4217 codes"
        elif s.get("iso3166_valid_percentage", 0) >= 95:
            guess, conf, why = "country", 0.8, "ISO-3166 codes"
        elif s.get("is_numeric") and s.get("fractional_percentage", 0) >= 20:
            guess, conf, why = "amount", 0.6, "decimal values"
        elif s.get("unique_count", 0) / n >= 0.99 and not s.get("is_numeric"):
            guess, conf, why = "identifier", 0.6, "unique per row"
        elif s.get("whitespace_percentage", 0) >= 50 and s.get("mean_length", 0) >= 20:
            guess, conf, why = "free_text", 0.6, "long free text"
        elif s.get("unique_count", 99) <= 6 and not s.get("is_numeric"):
            guess, conf, why = "status", 0.4, "few distinct labels"
        if guess:
            out.append({"column": c, "concept": guess, "confidence": conf, "reason": why, "source": "heuristic"})
    return out


async def suggest_mappings(metadata: dict, column_map: dict) -> dict:
    prior = heuristic_mappings(metadata, column_map)
    unmapped = {c: _stat_summary(s) for c, s in metadata.get("columns", {}).items()
                if not (column_map.get(c) or {}).get("concepts")}
    if not unmapped:
        return {"suggestions": [], "mode": "none-needed"}
    if not llm_available():
        return {"suggestions": prior, "mode": "heuristic"}
    red = {c: _alias(c) for c in unmapped if matches(c, CONCEPTS["special_category"]) or matches(c, CONCEPTS["credential"])}
    system = ("You map opaque dataset columns to regulatory concepts using ONLY the column name and the "
              "statistical profile given (no values exist). Return JSON list items "
              '{"column","concept","confidence"(0-1),"reason"}. Allowed concepts: ' + ", ".join(MAPPABLE) +
              ". Omit columns you cannot map. Be conservative.")
    user = json.dumps({red.get(c, c): s for c, s in unmapped.items()}, indent=1)
    try:
        resp = await invoke_llm_with_fallback_async([SystemMessage(content=system), HumanMessage(content=user)], "fast")
        txt = resp.content.replace("```json", "").replace("```", "")
        m = re.search(r"\[.*\]", txt, re.S)
        items = json.loads(m.group(0) if m else txt)
        back = {v: k for k, v in red.items()}
        sug = []
        for it in items:
            col = back.get(it.get("column"), it.get("column"))
            if col in unmapped and it.get("concept") in MAPPABLE:
                sug.append({"column": col, "concept": it["concept"], "confidence": float(it.get("confidence", 0.5)),
                            "reason": str(it.get("reason", ""))[:160], "source": "model"})
        have = {s["column"] for s in sug}
        return {"suggestions": sug + [p for p in prior if p["column"] not in have], "mode": "model", "model": FAST_MODEL}
    except Exception as e:
        return {"suggestions": prior, "mode": "heuristic", "note": f"model unavailable: {type(e).__name__}"}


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
        "blockers": scores.get("blockers"),
        "opinion": opinion_for(scores.get("health_score"), scores.get("blockers")),
        "rows": metadata.get("total_rows"), "columns": [red.get(c, c) for c in cols],
        "dimension_scores": scores.get("dimension_scores", {}),
        "rule_results": {k: {x: v.get(x) for x in ("passed", "assessable", "score", "weight", "dimension",
                                                    "severity", "details")}
                         for k, v in scores.get("rule_results", {}).items()},
        "remediation": analysis.get("remediation_steps", []),
        "citations": {k: [c["id"] for c in v] for k, v in (analysis.get("citations") or {}).items()},
        "grounding": analysis.get("grounding", {}),
    }
    ctx = _redact_text(json.dumps(data, indent=1), red)
    if not llm_available():
        fails = failing_rules(scores)
        return (f"**Offline auditor mode** (no model key configured).\n\n"
                f"- Score: **{data['health_score']}/100** ({data['opinion']} opinion), coverage {data['coverage']}%\n"
                + (f"- Blockers: {', '.join(f'`{b}`' for b in data['blockers'])}\n" if data["blockers"] else "")
                + f"- Failing rules ({len(fails)}): " + (", ".join(f"`{k}`" for k in fails) or "none"))
    system = """You are the FinAUDIT Independent Auditor. Answer strictly from the Context JSON, which carries a
verified signature. Scores and verdicts are computed by deterministic code and are final; never invent numbers.
If a rule is "assessable": false, say it could not be evaluated from metadata rather than calling it passed.
Cite regulation clause ids only when they appear in 'citations'. Use Markdown. Opinion bands: Unqualified >= 90,
Qualified 70-90, Adverse < 70 or whenever a blocker failed."""
    msgs = [SystemMessage(content=system)]
    for turn in (history or [])[-6:]:
        if turn.get("role") == "user":
            msgs.append(HumanMessage(content=str(turn.get("text", ""))[:2000]))
        elif turn.get("role") == "assistant":
            msgs.append(AIMessage(content=str(turn.get("text", ""))[:2000]))
    msgs.append(HumanMessage(content=f"Context JSON:\n{ctx}\n\nQuestion: {question}"))
    try:
        out = (await invoke_llm_with_fallback_async(msgs, "fast")).content
        for real, alias in red.items():
            out = out.replace(alias, real)
        return out
    except Exception as e:
        return f"Auditor error: {e}"
