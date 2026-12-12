"""
Randomised profile fuzzing — "auditing the auditor".

Generates synthetic projections (never data) by sampling column names from an
adversarial vocabulary and drawing every statistic across its boundary
conditions. A rule that never fails across the campaign is *unconditional*:
it contributes weight without contributing evidence.

Works for both the Phase 1 engine (which reads only the Phase 1 statistics)
and the Phase 2 engine (which also reads the value-detector statistics).
"""
import random
import time

NAMES = """
transaction_id txn_id id uuid ref key order_number customer_id client_id account_id wallet_id iban
counterparty merchant_id amount total_amount subtotal tax fee price balance exposure principal
credit debit value currency ccy country nation nationality national_id city zip postal_code address
street state region residency domicile jurisdiction date transaction_date created_at updated_at
updated_by modified_by timestamp settled_on value_date period email phone mobile name first_name
customer_name ssn passport tax_id dob birth_date gender kyc_status kyc_document_id source_of_funds
income employment remitter beneficiary pan pan_raw card_number credit_card masked_pan card_token cvv
cvc security_code track2_data magnetic_stripe password secret api_key consent consent_flag
lawful_basis purpose retention_expires purge_date ttl deleted_at audit_log access_log history
version status state stage gl_code ledger_ref reconciled device_id ip_address geo_lat session_id
user_agent trace_id correlation_id rrn stan fraud_score avs_result risk_score role acl key_id
encrypted_blob hiv_status religion col_1 col_2 f_042 x data misc designation mandate_id candidate_ref
validated_by notes description memo counterparty_lei lei transaction_type direction comments
""".split()


def _date(rng, lo=-900, hi=900):
    import datetime as dt
    return (dt.datetime.now() + dt.timedelta(days=rng.randint(lo, hi))).replace(microsecond=0).isoformat()


def random_profile(rng: random.Random) -> dict:
    n = rng.choice([0, 1, 5, 10, 100, 1000, 50000])
    k = rng.randint(1, 24)
    cols = {}
    for name in rng.sample(NAMES, k):
        numeric = rng.random() < 0.45
        nullp = rng.choice([0.0, 0.0, 1.0, 5.0, 20.0, 45.0, 60.0, 85.0, 95.0, 100.0, rng.uniform(0, 100)])
        s = {"dtype": "float64" if numeric else "object", "null_percentage": nullp,
             "null_count": int(n * nullp / 100), "is_numeric": numeric,
             "unique_count": rng.choice([0, 1, max(n // 2, 0), n, max(n - 1, 0), rng.randint(0, max(n, 1))])}
        if numeric:
            s.update({"min": rng.choice([-100.0, -0.01, 0.0, 1.0, 50.0]), "max": rng.choice([0.0, 10.0, 1e6, 1e15]),
                      "mean": rng.uniform(-10, 1000), "negative_count": rng.choice([0, 0, 1, n // 10, n]),
                      "zero_count": rng.choice([0, 1, n]), "fractional_percentage": rng.choice([0.0, 30.0, 100.0]),
                      "pan_luhn_match_percentage": rng.choice([0.0, 0.0, 60.0, 100.0])})
            if rng.random() < 0.5:
                s.update({"benford_n": rng.choice([300, 5000]), "benford_mad": rng.choice([0.002, 0.01, 0.014, 0.03, 0.08])})
        else:
            pick = lambda: rng.choice([0.0, 0.0, 10.0, 50.0, 89.0, 91.0, 96.0, 100.0])  # noqa: E731
            for p in ("email", "phone", "iso_date", "currency_code", "country_code"):
                s[f"{p}_match_percentage"] = pick()
                s[f"{p}_match_count"] = int(n * s[f"{p}_match_percentage"] / 100)
            s.update({"iso4217_valid_percentage": pick(), "iso3166_valid_percentage": pick(),
                      "date_like_match_percentage": pick(), "non_iso_date_percentage": pick(),
                      "pan_luhn_match_percentage": rng.choice([0.0, 0.0, 0.0, 15.0, 60.0, 100.0]),
                      "masked_pan_match_percentage": pick(), "track_data_match_percentage": rng.choice([0.0, 0.0, 70.0]),
                      "cvv_shape_percentage": pick(), "max_length": rng.choice([5, 40, 120, 300, 5000]),
                      "mean_length": 10.0, "contains_digit_percentage": pick(), "numeric_text_percentage": pick(),
                      "mean_entropy": rng.choice([1.0, 2.5, 3.5]), "label_variant_count": rng.choice([0, 0, 1, 3]),
                      "whitespace_percentage": pick(), "lei_shape_percentage": pick(),
                      "freetext_ssn_percentage": rng.choice([0.0, 0.0, 2.0]),
                      "freetext_iban_percentage": rng.choice([0.0, 0.0, 1.0]),
                      "freetext_email_percentage": rng.choice([0.0, 0.0, 5.0]),
                      "freetext_card_percentage": rng.choice([0.0, 0.0, 0.5])})
            s["freetext_pii_percentage"] = (s["freetext_ssn_percentage"] + s["freetext_iban_percentage"]
                                            + s["freetext_email_percentage"] + s["freetext_card_percentage"])
            if s["lei_shape_percentage"] > 0:
                s["lei_valid_percentage"] = rng.choice([s["lei_shape_percentage"], 0.0, 90.0])
            if rng.random() < 0.6:
                s.update({"min_date": _date(rng, -20000, 0), "max_date": _date(rng),
                          "max_past_date": _date(rng, -900, 0), "future_date_count": rng.choice([0, 0, 1, n]),
                          "impossible_date_count": rng.choice([0, 0, 1, n // 5]), "pre_1900_count": rng.choice([0, 0, 2])})
        cols[name] = s
    checks = {"duplicate_row_count": rng.choice([0, 0, 1, n // 3])}
    if rng.random() < 0.5:
        rows = max(n, 1)
        checks["arithmetic_checks"] = [{"target": "total_amount", "components": ["subtotal", "tax"],
                                        "rows_checked": rows, "violations": rng.choice([0, 0, 1, rows // 2])}]
    if rng.random() < 0.4:
        checks["negative_context"] = {"type_column": "transaction_type",
                                      "unexplained_negatives": {c: rng.choice([0, 0, 3]) for c in cols}}
    if rng.random() < 0.5:
        rows = max(n, 1)
        checks["currency_country_check"] = {"currency_column": "currency", "country_column": "country",
                                            "rows_checked": rows, "mismatches": rng.choice([0, 0, rows // 50, rows // 2])}
    return {"total_rows": n, "total_columns": k, "columns": cols, "dataset_checks": checks}


def fuzz(engine_cls, scorer, standards, profiles=30000, seed=42, baseline_rate=0.5):
    """Return per-rule fail counts, assessable counts and a per-standard floor."""
    rng = random.Random(seed)
    fails, seen, assessed, weights, crashes = {}, {}, {}, {}, {}
    t0 = time.perf_counter()
    for _ in range(profiles):
        m = random_profile(rng)
        base = random_profile(rng) if rng.random() < baseline_rate else None
        for std in standards:
            try:
                eng = engine_cls(m, baseline=base)
            except TypeError:
                eng = engine_cls(m)
            try:
                results = eng.run_compliance(std)
            except (ZeroDivisionError, KeyError, TypeError, ValueError) as e:
                crashes[std] = crashes.get(std, 0) + 1
                crashes.setdefault("examples", {}).setdefault(std, f"{type(e).__name__}: {e}")
                continue
            for key, r in results.items():
                seen[(std, key)] = seen.get((std, key), 0) + 1
                weights[(std, key)] = r["weight"]
                if r.get("assessable", True):
                    assessed[(std, key)] = assessed.get((std, key), 0) + 1
                    if not r["passed"]:
                        fails[(std, key)] = fails.get((std, key), 0) + 1
    elapsed = time.perf_counter() - t0
    report = {}
    for std in standards:
        keys = [k for (s, k) in seen if s == std]
        total_w = sum(weights[(std, k)] for k in keys)
        uncond = [k for k in keys if assessed.get((std, k)) and not fails.get((std, k))]
        never = [k for k in keys if not assessed.get((std, k))]
        report[std] = {
            "rules": len(keys), "weight": total_w,
            "unconditional": uncond,
            "unconditional_weight": sum(weights[(std, k)] for k in uncond),
            "never_assessable": never,
            "floor_pct": round(sum(weights[(std, k)] for k in uncond) / total_w * 100, 1) if total_w else 0,
            "fail_rates": {k: round(fails.get((std, k), 0) / max(assessed.get((std, k), 1), 1) * 100, 1) for k in keys},
        }
    return {"profiles": profiles, "evaluations": profiles * len(standards), "seconds": round(elapsed, 2),
            "crashes": crashes, "standards": report}
