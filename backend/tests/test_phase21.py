"""Phase 2.1 tests: DuckDB engine, new detectors/rules, agentic grounding, codegen, signed context, CLI."""
import copy
import json
import os
import sqlite3
import sys

import duckdb
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("GOOGLE_API_KEY", None)
os.environ["APIZIE_API_KEY"] = ""
os.environ.setdefault("FINAUDIT_LEDGER_PATH", os.path.join(os.path.dirname(__file__), "_ledger_test21.jsonl"))
os.environ.setdefault("FINAUDIT_HISTORY_DB", os.path.join(os.path.dirname(__file__), "_history_test21.db"))

from benchmarks.datasets import CORPUS, card_leak, defective, governed  # noqa: E402
from core.rules_engine import STANDARDS, RulesEngine  # noqa: E402
from services.ingestion import profile_dataset, profile_dataset_pandas  # noqa: E402
from services.profiler_sql import profile_dataframe  # noqa: E402
from services.scoring import calculate_scores, opinion_for  # noqa: E402


@pytest.fixture(scope="module")
def d1():
    return profile_dataset(governed(3000))


@pytest.fixture(scope="module")
def d2():
    return profile_dataset(defective(3000))


def verdicts(m, std):
    return {k: r["passed"] for k, r in RulesEngine(m).run_compliance(std).items()}


# --- DuckDB engine ------------------------------------------------------------
@pytest.mark.parametrize("name", list(CORPUS))
def test_duckdb_matches_pandas_verdicts(name):
    df = CORPUS[name](1500)
    df.iloc[2, 7] = np.nan
    a, b = profile_dataset_pandas(df), profile_dataframe(df)
    assert a["dataset_checks"] == b["dataset_checks"]
    for std in STANDARDS:
        assert verdicts(a, std) == verdicts(b, std), (name, std)


def test_duckdb_reservoir_sample_is_seeded():
    df = governed(4000)
    a = profile_dataframe(df, detector_sample=500)
    b = profile_dataframe(df, detector_sample=500)
    assert a == b and a["detector_mode"] == "sampled"
    assert a["columns"]["transaction_id"]["unique_count"] == 4000   # exact, not sampled


def test_strict_pushdown_keeps_values_in_engine(tmp_path):
    from services.connectors import profile_source
    p = tmp_path / "g.parquet"
    governed(1000).to_parquet(p)
    m = profile_source(str(p), strict_pushdown=True)
    assert m["detector_mode"] == "strict-pushdown"
    assert "pan_luhn_match_percentage" not in m["columns"]["masked_pan"]
    assert m["columns"]["currency"]["iso4217_valid_percentage"] == 100.0


# --- new detectors and rules ---------------------------------------------------
def test_governed_passes_all_standards(d1):
    for std in STANDARDS:
        s = calculate_scores(RulesEngine(d1).run_compliance(std))
        assert s["overall_score"] == 100.0 and not s["blockers"], std


def test_refunds_with_type_are_not_errors(d1):
    r = RulesEngine(d1).run_compliance("General")["accuracy_negative_amounts"]
    assert r["passed"] and "refund" in r["details"]


@pytest.mark.parametrize("rule,std", [("security_free_text_pii", "General"), ("gdpr_free_text_pii", "GDPR"),
                                      ("aml_benford_anomaly", "AML"), ("aml_lei_validity", "AML"),
                                      ("basel_counterparty_lei", "Basel")])
def test_new_rules_fire_on_planted_defects(d1, d2, rule, std):
    assert verdicts(d1, std)[rule] is True
    assert verdicts(d2, std)[rule] is False


def test_pan_in_free_text_is_a_blocker():
    df = governed(400)
    df.loc[:5, "notes"] = "Card on file 4111 1111 1111 1111 call back"
    s = calculate_scores(RulesEngine(profile_dataset(df)).run_compliance("PCI DSS"))
    assert "pci_pan_in_free_text" in s["blockers"]
    assert opinion_for(99.0, s["blockers"]) == "Adverse"


def test_benford_not_applicable_on_small_samples():
    m = profile_dataset(governed(100))
    assert RulesEngine(m).run_compliance("AML")["aml_benford_anomaly"]["assessable"] is False


def test_lei_checksum():
    from services.ingestion import _lei_ok
    assert _lei_ok("5493001KJTIIGC8Y1R12")
    assert not _lei_ok("5493001KJTIIGC8Y1R13")


def test_rule_count_and_no_unconditional():
    from benchmarks.fuzz import fuzz
    eng = RulesEngine({"total_rows": 0, "columns": {}})
    assert sum(len(eng.run_compliance(s)) for s in STANDARDS) == 66
    rep = fuzz(RulesEngine, calculate_scores, STANDARDS, profiles=1200, seed=11)
    assert all(not r["unconditional"] for r in rep["standards"].values())


# --- human-in-the-loop mapping ----------------------------------------------------
def test_confirmed_mapping_restores_opaque_dataset():
    m = profile_dataset(CORPUS["D4 opaque"](1500))
    before = calculate_scores(RulesEngine(m).run_compliance("AML"))["overall_score"]
    names = list(governed(5).columns)
    aliases = {f"col_{names.index('kyc_document_id'):02d}": "kyc_strict",
               f"col_{names.index('source_of_funds'):02d}": "source_of_funds",
               f"col_{names.index('account_id'):02d}": "account_link",
               f"col_{names.index('city'):02d}": "address",
               f"col_{names.index('postal_code'):02d}": "address",
               f"col_{names.index('updated_by'):02d}": "audit"}
    after = calculate_scores(RulesEngine(m, aliases=aliases).run_compliance("AML"))
    assert after["overall_score"] > before + 30
    assert RulesEngine(m, aliases=aliases).run_compliance("AML")["aml_kyc_identifier"]["evidence"] == "mapping"


def test_heuristic_mapping_suggestions():
    from ai.agent import heuristic_mappings
    m = profile_dataset(CORPUS["D4 opaque"](800))
    sug = {s["column"]: s["concept"] for s in heuristic_mappings(m, RulesEngine(m).column_map())}
    assert sug, "expected suggestions for opaque columns"
    assert set(sug.values()) <= {"pan", "lei", "temporal", "currency", "country", "amount", "identifier",
                                 "free_text", "status"}


# --- retrieval + verifier ---------------------------------------------------------
def test_citations_come_from_corpus():
    from ai import retrieval
    m = profile_dataset(card_leak(300))
    rules = RulesEngine(m).run_compliance("PCI DSS")
    cites = retrieval.citations_for_rule("pci_no_cvv", rules["pci_no_cvv"], "PCI DSS")
    assert cites[0]["id"].startswith("PCI DSS v4.0 Req 3.3.1")
    assert all(c["id"] in retrieval.known_ids() for c in cites)


def test_verifier_rejects_invented_clause():
    from ai.agent import narrative_verifier, regulatory_retriever
    m = profile_dataset(card_leak(300))
    scores = calculate_scores(RulesEngine(m).run_compliance("PCI DSS"))
    cites = regulatory_retriever({"scores": scores, "compliance_standard": "PCI DSS"})["citations"]
    state = {"scores": scores, "citations": cites, "analysis": {
        "executive_summary": "x", "risk_assessment": "", "generated_by": "llm",
        "remediation_steps": [{"issue": "cvv", "action": "drop", "priority": "CRITICAL",
                               "rule_ids": ["pci_no_cvv"], "citations": ["PCI DSS v9 Req 42.7"]}]}}
    out = narrative_verifier(state)["analysis"]
    assert out["grounding"]["invented_clauses"] == ["PCI DSS v9 Req 42.7"]
    step = next(s for s in out["remediation_steps"] if "pci_no_cvv" in s["rule_ids"])
    assert step["citations"] and all(c.startswith(("PCI", "Visa", "GDPR")) for c in step["citations"])


def test_structured_plan_schema():
    from ai.agent import RemediationPlan
    p = RemediationPlan.model_validate({"executive_summary": "s", "risk_assessment": "r", "remediation_steps": [
        {"issue": "i", "action": "a", "priority": "HIGH", "rule_ids": ["x"]}]})
    assert p.remediation_steps[0].citations == []
    with pytest.raises(Exception):
        RemediationPlan.model_validate({"executive_summary": "s", "risk_assessment": "r", "remediation_steps": [
            {"issue": "i", "action": "a", "priority": "URGENT", "rule_ids": []}]})


# --- executable remediation ----------------------------------------------------
def test_generated_sql_runs_and_fixes_blockers():
    from fastapi.testclient import TestClient
    from main import app
    from services.remediation import build_artifacts
    import yaml
    csv = TestClient(app).get("/api/sample-dataset?kind=risky&rows=400").content
    df = pd.read_csv(pd.io.common.BytesIO(csv))
    m = profile_dataset(df)
    eng = RulesEngine(m)
    rules = eng.run_compliance("PCI DSS")
    art = build_artifacts(rules, eng.column_map(), m, "PCI DSS")
    con = duckdb.connect()
    con.register("src", df)
    con.execute("CREATE TABLE dataset AS SELECT * FROM src")
    con.execute(art["sql"])
    fixed = con.execute("SELECT * FROM dataset").df()
    after = calculate_scores(RulesEngine(profile_dataset(fixed)).run_compliance("PCI DSS"))
    assert calculate_scores(rules)["blockers"] and not after["blockers"]
    assert json.loads(art["great_expectations"])["expectations"]
    assert yaml.safe_load(art["dbt"])["version"] == 2


# --- drift + history ---------------------------------------------------------------
def test_drift_flags_new_sensitive_column(d1):
    from services.drift import compute_drift
    cur = copy.deepcopy(d1)
    cur["columns"]["card_number_raw"] = {"dtype": "object", "null_percentage": 0, "unique_count": 10,
                                         "pan_luhn_match_percentage": 100.0}
    d = compute_drift(d1, cur)
    assert d["new_sensitive"] == ["card_number_raw"] and d["breaking"]


def test_history_records_and_trends(d1):
    from services import history
    from services.provenance import provenance_service
    prov = provenance_service.sign_record({"x": 1})
    history.record("unit.csv", prov, "GDPR", calculate_scores(RulesEngine(d1).run_compliance("GDPR")), "Unqualified", d1)
    assert history.trend("unit.csv")[-1]["standard"] == "GDPR"
    assert history.previous_snapshot("unit.csv")["metadata"]["columns"]
    assert "transaction_id" in history.by_fingerprint(prov["fingerprint"])["metadata"]["columns"]


# --- signed context -----------------------------------------------------------------
def test_signed_context_blocks_tampering():
    from fastapi.testclient import TestClient
    from main import app
    c = TestClient(app)
    csv = c.get("/api/sample-dataset?kind=governed&rows=200").content
    res = c.post("/api/analyze", files={"file": ("g.csv", csv, "text/csv")}).json()
    ctx = {"standard": res["standard"], "scores": res["scores"], "metadata": res["metadata"], "analysis": res["analysis"]}
    ok = c.post("/api/chat", json={"question": "score?", "context": ctx, "provenance": res["provenance"]})
    assert ok.status_code == 200
    forged = copy.deepcopy(ctx)
    forged["scores"]["health_score"] = 100.0 if res["scores"]["health_score"] != 100.0 else 12.0
    assert c.post("/api/chat", json={"question": "score?", "context": forged,
                                     "provenance": res["provenance"]}).status_code == 403
    meta2 = copy.deepcopy(res["metadata"])
    meta2["total_rows"] += 1
    assert c.post("/api/analyze/re-evaluate", json={"metadata": meta2, "provenance": res["provenance"]}).status_code == 403
    assert c.post("/api/mapping/suggest", json={"metadata": res["metadata"],
                                                "provenance": res["provenance"]}).status_code == 200
    assert c.get(f"/api/ledger/{res['provenance']['fingerprint']}").json()["found"] is True
    assert c.post("/api/analyze", files={"file": ("e.csv", b"a,b\n", "text/csv")}).status_code == 422


# --- reference data (mocked; no network in tests) -------------------------------------
def test_reference_currency_list_is_used(monkeypatch):
    from services import reference
    monkeypatch.setenv("APIZIE_API_KEY", "test")
    monkeypatch.setattr(reference, "_get", lambda *a, **k: {
        "project": "finance:open-er-api", "data": {"rates": {"USD": 1, "EUR": 0.9, "GBP": 0.8, "INR": 90, "SGD": 1.3}},
        "source": {"provider": "open.er-api.com", "url": "u", "retrievedAt": "t"}})
    ref = reference.reference_for_profiling(True)
    m = profile_dataset(governed(300), reference=ref)
    r = RulesEngine(m).run_compliance("General")["validity_currency_code"]
    assert "live reference list" in r["details"] and m["reference"]["currency_count"] == 5


def test_reference_premium_reports_plan_required(monkeypatch):
    from services import reference
    monkeypatch.setenv("APIZIE_API_KEY", "test")

    def deny(*a, **k):
        raise reference.ReferenceError("finance_plan_required", "plan")
    monkeypatch.setattr(reference, "_get", deny)
    with pytest.raises(reference.ReferenceError) as e:
        reference.lei_lookup(["5493001KJTIIGC8Y1R12"])
    assert e.value.code == "finance_plan_required"


# --- CLI -------------------------------------------------------------------------------
def test_cli_gate_exit_codes(tmp_path):
    import finaudit_cli
    good, bad = tmp_path / "good.parquet", tmp_path / "bad.csv"
    governed(800).to_parquet(good)
    card_leak(300).to_csv(bad, index=False)
    assert finaudit_cli.main(["audit", str(good), "--standard", "all", "--fail-under", "90", "-q"]) == 0
    assert finaudit_cli.main(["audit", str(bad), "--standard", "pci", "-q",
                              "--sql-fix", str(tmp_path / "fix.sql")]) == 1
    assert "DROP COLUMN" in (tmp_path / "fix.sql").read_text()
    assert finaudit_cli.main(["audit", str(tmp_path / "missing.csv"), "-q"]) == 2


def test_cli_sqlite_and_sqlalchemy_pushdown(tmp_path):
    from services.connectors import profile_source, profile_sqlalchemy
    db = tmp_path / "bank.db"
    con = sqlite3.connect(db)
    governed(300).to_sql("payments", con, index=False)
    con.close()
    a = profile_source(f"sqlite:///{db}", table="payments")
    b = profile_sqlalchemy(f"sqlite:///{db}", "payments")
    assert a["total_rows"] == b["total_rows"] == 300
    assert b["detector_mode"] == "strict-pushdown"
    assert calculate_scores(RulesEngine(b).run_compliance("Basel"))["coverage"] > 50


def teardown_module(_):
    for k in ("FINAUDIT_LEDGER_PATH", "FINAUDIT_HISTORY_DB"):
        try:
            os.remove(os.environ[k])
        except OSError:
            pass


def test_sql_script_only_says_nothing_to_fix_when_true(d1):
    from services.remediation import build_sql
    clean = RulesEngine(d1)
    assert "No failing rule has an automatic SQL fix" in build_sql(clean.run_compliance("PCI DSS"), clean.column_map(), d1)
    m = profile_dataset(card_leak(200))
    eng = RulesEngine(m)
    sql = build_sql(eng.run_compliance("PCI DSS"), eng.column_map(), m)
    assert "DROP COLUMN" in sql and "No failing rule has an automatic SQL fix" not in sql


def test_history_page_filters_reopen_and_prefetch_not_recorded():
    from fastapi.testclient import TestClient
    from main import app
    c = TestClient(app)
    csv = c.get("/api/sample-dataset?kind=risky&rows=200").content
    res = c.post("/api/analyze", files={"file": ("hist_page.csv", csv, "text/csv")}).json()
    before = c.get("/api/history/runs?q=hist_page").json()["summary"]["count"]
    pre = c.post("/api/analyze/re-evaluate", json={"metadata": res["metadata"], "standard": "PCI DSS",
                                                   "filename": "hist_page.csv", "provenance": res["provenance"],
                                                   "record": False})
    assert pre.status_code == 200
    page = c.get("/api/history/runs?q=hist_page").json()
    assert page["summary"]["count"] == before          # background pre-computation is not an audit
    row = page["runs"][0]
    assert row["filename"] == "hist_page.csv" and row["reopenable"] and row["rows"] == 200
    assert c.get("/api/history/runs?q=hist_page&opinion=Unqualified").json()["summary"]["count"] == 0
    assert c.get("/api/history/runs?q=hist_page&blockers=true").json()["summary"]["with_blockers"] >= 1
    hit = c.get(f"/api/history/run/{row['id']}").json()
    again = c.post("/api/analyze/re-evaluate", json={"metadata": hit["metadata"], "standard": hit["standard"],
                                                     "filename": hit["filename"], "provenance": hit["provenance"]})
    assert again.status_code == 200


def test_verify_sample_genuine_passes_tampered_fails():
    from fastapi.testclient import TestClient
    from main import app
    from services.provenance import provenance_service
    c = TestClient(app)
    s = c.get("/api/verify/sample").json()
    g, t = s["genuine"], s["tampered"]
    assert provenance_service.verify(g["provenance"], g)["valid"] is True
    assert provenance_service.verify(t["provenance"], t)["valid"] is False
    assert c.get(f"/api/ledger/{g['provenance']['fingerprint']}").json()["found"] is True
    before = len(c.get("/api/history/runs").json()["runs"])
    c.get("/api/verify/sample")
    assert len(c.get("/api/history/runs").json()["runs"]) == before  # cached, not recorded
