"""Phase 2 regression tests: run with `cd backend && python -m pytest tests -q`."""
import copy
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("GOOGLE_API_KEY", None)
os.environ["FINAUDIT_LEDGER_PATH"] = os.path.join(os.path.dirname(__file__), "_ledger_test.jsonl")
os.environ["FINAUDIT_HISTORY_DB"] = os.path.join(os.path.dirname(__file__), "_history_test.db")
os.environ["APIZIE_API_KEY"] = ""

from benchmarks.datasets import card_leak, defective, governed, spoofed  # noqa: E402
from benchmarks.fuzz import fuzz  # noqa: E402
from core.rules_engine import STANDARDS, RulesEngine  # noqa: E402
from core.vocab import is_event_time, matches_concept, tokenize  # noqa: E402
from services.drift import compute_drift  # noqa: E402
from services.ingestion import profile_dataset  # noqa: E402
from services.provenance import provenance_service  # noqa: E402
from services.scoring import calculate_scores  # noqa: E402


@pytest.fixture(scope="module")
def d1():
    return profile_dataset(governed(3000))


@pytest.fixture(scope="module")
def d2():
    return profile_dataset(defective(3000))


def general(m):
    return RulesEngine(m).run_compliance("General Transaction")


# --- token-aware matching ---------------------------------------------------
def test_tokenizer():
    assert tokenize("updatedBy") == ("updated", "by")
    assert tokenize("CreditCardPAN") == ("credit", "card", "pan")


@pytest.mark.parametrize("name", ["updated_by", "validated_by", "mandate_id", "candidate_ref"])
def test_no_date_collisions(name):
    assert not is_event_time(name)


@pytest.mark.parametrize("name", ["national_id", "designation"])
def test_no_country_collisions(name):
    assert not matches_concept(name, "country")


def test_ip_address_is_not_postal():
    assert not matches_concept("ip_address", "address")


@pytest.mark.parametrize("name", ["created_at", "settled_on", "transaction_date", "posted_ts"])
def test_event_time(name):
    assert is_event_time(name)


# --- the Phase 1 defects are fixed -----------------------------------------
def test_governed_dataset_scores_100(d1):
    s = calculate_scores(general(d1))
    assert s["overall_score"] == 100.0, [k for k, r in s["rule_results"].items() if r["passed"] is False]
    assert s["rule_counts"]["failed"] == 0


def test_staleness_not_masked_by_future_retention(d2):
    r = general(d2)["timeliness_dataset_age"]
    assert r["passed"] is False
    days = int(r["details"].split("newest event ")[1].split(" days")[0])
    assert days >= 400


def test_dd_mm_yyyy_created_at_detected(d2):
    r = general(d2)["validity_date_format"]
    assert r["passed"] is False and "created_at" in r["columns"]


def test_customer_id_no_longer_masks_kyc(d2):
    assert general(d2)["completeness_kyc_id"]["passed"] is False
    assert RulesEngine(d2).run_compliance("AML")["aml_kyc_identifier"]["passed"] is False


def test_refunds_and_zero_not_negative():
    m = profile_dataset(pd.DataFrame({"amount": [0.0, 5.5, 3.25] * 10, "refund_amount": [-1.0, 0.0, -2.5] * 10}))
    assert general(m)["accuracy_negative_amounts"]["passed"] is True


# --- value-level detection ---------------------------------------------------
def test_renamed_pan_and_track_detected_by_value():
    m = profile_dataset(spoofed(500))
    pci = RulesEngine(m).run_compliance("PCI DSS")
    assert pci["pci_pan_masking"]["passed"] is False
    assert "ref_value_a" in pci["pci_pan_masking"]["columns"]
    assert pci["pci_metadata_processing"]["passed"] is False


def test_masked_pan_column_passes():
    m = profile_dataset(pd.DataFrame({"card_number": ["411111******1111"] * 20}))
    assert general(m)["security_pan_storage"]["passed"] is True


def test_named_raw_pan_fails():
    m = profile_dataset(card_leak(300))
    assert general(m)["security_pan_storage"]["passed"] is False
    assert general(m)["security_cvv_storage"]["passed"] is False


def test_profile_contains_no_raw_values():
    df = card_leak(200)
    m = profile_dataset(df)
    blob = str(m)
    for v in df["pan_raw"].head(50):
        assert v not in blob


def test_small_n_suppression():
    m = profile_dataset(pd.DataFrame({"salary": [123456.0]}))
    assert "max" not in m["columns"]["salary"] and m["columns"]["salary"]["extrema_suppressed"]


def test_strict_privacy_mode(d1):
    m = profile_dataset(governed(200), privacy_mode="strict")
    assert all("min" not in c for c in m["columns"].values())
    assert calculate_scores(general(m))["overall_score"] == 100.0


# --- scoring ----------------------------------------------------------------
def test_non_assessable_excluded_from_denominator():
    s = calculate_scores(RulesEngine({"total_rows": 10, "columns": {}}).run_compliance("PCI DSS"))
    assert s["coverage"] < 100
    assert s["rule_results"]["pci_secure_transmission"]["assessable"] is False


def test_specialised_standards_have_multiple_dimensions(d1):
    for std in STANDARDS[1:]:
        dims = calculate_scores(RulesEngine(d1).run_compliance(std))["dimension_scores"]
        assert len(dims) >= 2, std


def test_determinism(d1):
    outs = {str(calculate_scores(general(d1))) for _ in range(20)}
    assert len(outs) == 1


def test_no_unconditional_rules():
    rep = fuzz(RulesEngine, calculate_scores, STANDARDS, profiles=1500, seed=3)
    for std, r in rep["standards"].items():
        assert r["unconditional"] == [], (std, r["unconditional"])
    assert rep["crashes"] == {}


# --- drift ------------------------------------------------------------------
def test_drift_detects_removed_and_retyped(d1):
    cur = copy.deepcopy(d1)
    cur["columns"].pop("kyc_document_id")
    cur["columns"]["subtotal"]["dtype"] = "object"
    d = compute_drift(d1, cur)
    assert d["removed"] == ["kyc_document_id"] and d["type_changed"] == ["subtotal"] and d["breaking"]
    r = RulesEngine(cur, baseline=d1).run_compliance("General")["consistency_schema_drift"]
    assert r["assessable"] and r["passed"] is False


# --- provenance -------------------------------------------------------------
def test_sign_verify_and_tamper(d1):
    scores = calculate_scores(general(d1))
    report = {"filename": "d1.csv", "standard": "General Transaction", "scores": scores,
              "metadata": d1, "analysis": {"executive_summary": "x"}}
    rec = provenance_service.build_record(report["filename"], report["standard"], scores, d1, report["analysis"])
    prov = provenance_service.sign_record(rec)
    assert prov["self_check"] is True
    assert provenance_service.verify(prov, report)["valid"] is True
    forged = copy.deepcopy(report)
    forged["scores"]["health_score"] = 99.9
    assert provenance_service.verify(prov, forged)["valid"] is False
    bad = dict(prov, fingerprint="0" * 64)
    assert provenance_service.verify(bad)["valid"] is False
    assert provenance_service.verify_ledger()["valid"] is True


# --- narrative verifier -------------------------------------------------------
def test_narrative_verifier_drops_ungrounded_and_injects_critical():
    from ai.agent import narrative_verifier
    m = profile_dataset(card_leak(300))
    scores = calculate_scores(general(m))
    state = {"scores": scores, "analysis": {
        "executive_summary": "The dataset scores 97/100.",
        "risk_assessment": "",
        "remediation_steps": [{"issue": "x", "action": "y", "priority": "LOW",
                               "rule_ids": ["accuracy_null_clusters"]}]}}
    out = narrative_verifier(state)["analysis"]
    g = out["grounding"]
    assert g["verified"] is False
    assert g["steps_dropped"] and "97" in g["unsupported_numbers"]
    assert "security_cvv_storage" in g["critical_injected"]


# --- API --------------------------------------------------------------------
def test_api_end_to_end():
    from fastapi.testclient import TestClient
    from main import app
    c = TestClient(app)
    assert c.get("/api/health").json()["status"] == "ok"
    csv = c.get("/api/sample-dataset?kind=risky&rows=200").content
    res = c.post("/api/analyze", files={"file": ("s.csv", csv, "text/csv")},
                 data={"standard": "PCI DSS"}).json()
    assert res["standard"] == "PCI DSS" and res["scores"]["overall_score"] < 70
    assert set(res["matrix"]) == set(STANDARDS)
    assert res["analysis"]["grounding"]["failing_rules_covered"] > 0
    v = c.post("/api/verify", json={"provenance": res["provenance"], "report": res}).json()
    assert v["valid"] is True
    unsigned = c.post("/api/analyze/re-evaluate", json={"metadata": res["metadata"], "standard": "GDPR",
                                                        "filename": "s.csv"})
    assert unsigned.status_code == 403
    res2 = c.post("/api/analyze/re-evaluate", json={"metadata": res["metadata"], "standard": "GDPR",
                                                    "filename": "s.csv", "provenance": res["provenance"]}).json()
    assert res2["standard"] == "GDPR"
    assert c.post("/api/analyze", files={"file": ("x.txt", b"a", "text/plain")}).status_code == 400
    assert c.get("/api/ledger").json()["integrity"]["valid"] is True


def teardown_module(_):
    for k in ("FINAUDIT_LEDGER_PATH", "FINAUDIT_HISTORY_DB"):
        try:
            os.remove(os.environ[k])
        except OSError:
            pass


def test_verify_survives_javascript_json_roundtrip():
    """Browsers serialise 100.0 as 100; the seal must not depend on that."""
    import json

    def js_roundtrip(x):
        if isinstance(x, float) and x.is_integer():
            return int(x)
        if isinstance(x, dict):
            return {k: js_roundtrip(v) for k, v in x.items()}
        if isinstance(x, list):
            return [js_roundtrip(v) for v in x]
        return x

    m = profile_dataset(governed(300))
    scores = calculate_scores(general(m))
    report = {"filename": "f.csv", "standard": "General Transaction", "scores": scores, "metadata": m,
              "analysis": {"executive_summary": "ok", "x": 3.0}}
    rec = provenance_service.build_record("f.csv", "General Transaction", scores, m, report["analysis"])
    report["provenance"] = provenance_service.sign_record(rec)
    browser = js_roundtrip(json.loads(json.dumps(report)))
    assert provenance_service.verify(browser["provenance"], browser)["valid"] is True
