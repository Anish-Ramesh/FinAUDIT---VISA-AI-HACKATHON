"""
Seeded synthetic benchmark corpus (no real persons, card numbers or entities).

D1 governed   well-named, complete, recent, unique keys; log-normal amounts;
              5% refunds carry negative amounts *and* a REFUND transaction type
D2 defective  nine planted defects P1..P9 (see PLANTED)
D3 card leak  D1 + pan_raw, cvv, track2_data
D4 opaque     D1 values, columns renamed col_00..col_NN
D5 spoofed    D3 with the three card columns renamed to innocuous names
"""
import numpy as np
import pandas as pd

PLANTED = {
    "P1": ("Duplicate transaction keys (2%)", ["uniqueness_transaction_id"]),
    "P2": ("Negative amounts not explained by type (400 rows)", ["accuracy_negative_amounts"]),
    "P3": ("Records 400 days stale", ["timeliness_dataset_age"]),
    "P4": ("Non-ISO dates in created_at", ["validity_date_format"]),
    "P5": ("45% nulls in customer_id", ["integrity_referential"]),
    "P6": ("KYC + source_of_funds dropped", ["completeness_kyc_id", "completeness_source_of_funds"]),
    "P7": ("SSNs and e-mails inside free-text notes (3%)", ["security_free_text_pii"]),
    "P8": ("Fabricated round amounts (35% of rows)", ["aml_benford_anomaly"]),
    "P9": ("LEIs with broken check digits (10%)", ["aml_lei_validity"]),
}
PLANTED_STANDARD = {"P8": "AML / FATF", "P9": "AML / FATF"}

NOTES = ["Recurring supplier payment", "Monthly subscription renewal", "Invoice settled on time",
         "Quarterly service fee", "Customer requested refund", "Card present purchase at store",
         "Online order dispatched", "Marketplace payout"]


def _luhn_complete(prefix_digits):
    digits = list(prefix_digits)
    total = 0
    for i, d in enumerate(reversed(digits)):
        d = int(d)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return "".join(digits) + str((10 - total % 10) % 10)


def fake_pans(rng, n):
    prefixes = rng.choice(["4", "51", "52", "37"], n)
    out = []
    for p in prefixes:
        body = p + "".join(map(str, rng.integers(0, 10, 15 - len(p))))
        out.append(_luhn_complete(body))
    return out


def _lei_check(base18: str) -> str:
    n = int("".join(str(int(ch, 36)) for ch in base18 + "00"))
    return f"{98 - n % 97:02d}"


def fake_leis(rng, n, pool=400):
    """Syntactically valid ISO 17442 LEIs (random, not registered entities)."""
    alphabet = np.array(list("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    base = ["5493" + "".join(rng.choice(alphabet, 14)) for _ in range(pool)]
    leis = [b + _lei_check(b) for b in base]
    return list(rng.choice(leis, n))


def governed(n=50_000, seed=1):
    rng = np.random.default_rng(seed)
    now = pd.Timestamp.now().normalize()
    cty = rng.choice(["US", "GB", "IN", "DE", "SG", "FR"], n)
    ccy_map = {"US": "USD", "GB": "GBP", "IN": "INR", "DE": "EUR", "SG": "SGD", "FR": "EUR"}
    sub = np.round(rng.lognormal(4.5, 1.6, n), 2) + 0.01
    tax = (sub * rng.choice([0.05, 0.08, 0.18], n)).round(2)
    ttype = np.where(rng.random(n) < 0.05, "REFUND", "PURCHASE")
    sign = np.where(ttype == "REFUND", -1.0, 1.0)
    days = rng.integers(0, 25, n)
    return pd.DataFrame({
        "transaction_id": [f"T{seed}{i:08d}" for i in range(n)],
        "transaction_type": ttype,
        "customer_id": [f"C{x:06d}" for x in rng.integers(0, 200_000, n)],
        "kyc_document_id": [f"K{x:08d}" for x in rng.integers(0, 10**8, n)],
        "account_id": [f"A{x:07d}" for x in rng.integers(0, 10**7, n)],
        "counterparty_lei": fake_leis(rng, n),
        "customer_email": [f"user{x}@example.com" for x in rng.integers(0, 10**6, n)],
        "subtotal": sub * sign,
        "tax": tax * sign,
        "total_amount": ((sub + tax) * sign).round(2),
        "currency": [ccy_map[c] for c in cty],
        "country": cty,
        "city": rng.choice(["Austin", "London", "Chennai", "Berlin", "Singapore", "Paris"], n),
        "postal_code": [f"{x:05d}" for x in rng.integers(10000, 99999, n)],
        "transaction_date": (now - pd.to_timedelta(days, unit="D")).strftime("%Y-%m-%d"),
        "created_at": (now - pd.to_timedelta(days, unit="D")).strftime("%Y-%m-%d"),
        "updated_by": rng.choice(["svc_ingest", "svc_recon", "ops_user"], n),
        "status": rng.choice(["SETTLED", "PENDING", "REFUNDED"], n),
        "source_of_funds": rng.choice(["SALARY", "BUSINESS", "SAVINGS", "INVESTMENT"], n),
        "card_token": [f"tok_{x:016x}" for x in rng.integers(0, 2**62, n)],
        "masked_pan": [f"411111******{x:04d}" for x in rng.integers(0, 10000, n)],
        "device_id": [f"D{x:05d}" for x in rng.integers(0, 99999, n)],
        "ip_address": [f"10.{a}.{b}.{c}" for a, b, c in rng.integers(0, 255, (n, 3))],
        "trace_id": [f"{x:012x}" for x in rng.integers(0, 2**46, n)],
        "fraud_score": rng.uniform(0, 1, n).round(4),
        "gl_code": rng.choice(["4000", "4010", "4020", "4100"], n),
        "retention_expires": (now + pd.Timedelta(days=5 * 365)).strftime("%Y-%m-%d"),
        "consent_basis": rng.choice(["CONTRACT", "CONSENT", "LEGAL_OBLIGATION"], n),
        "notes": rng.choice(NOTES, n),
    })


def defective(n=50_000, seed=2):
    df = governed(n, seed)
    rng = np.random.default_rng(seed + 100)
    now = pd.Timestamp.now().normalize()
    dup = rng.choice(n, n // 50, replace=False)                                   # P1
    df.loc[dup, "transaction_id"] = df.loc[(dup + 1) % n, "transaction_id"].values
    purchases = np.flatnonzero(df["transaction_type"].to_numpy() == "PURCHASE")
    neg = rng.choice(purchases, 400, replace=False)                               # P2 (unexplained)
    df.loc[neg, ["subtotal", "tax", "total_amount"]] *= -1
    stale = now - pd.Timedelta(days=400)                                          # P3
    days = rng.integers(0, 25, n)
    df["transaction_date"] = (stale - pd.to_timedelta(days, unit="D")).strftime("%Y-%m-%d")
    df["created_at"] = (stale - pd.to_timedelta(days, unit="D")).strftime("%d/%m/%Y")   # P4
    nul = rng.choice(n, int(n * 0.45), replace=False)                             # P5
    df.loc[nul, "customer_id"] = None
    df = df.drop(columns=["kyc_document_id", "source_of_funds"])                   # P6
    leak = rng.choice(n, int(n * 0.03), replace=False)                            # P7
    df.loc[leak, "notes"] = [f"Customer {rng.integers(100, 899)}-{rng.integers(10, 99)}-{rng.integers(1000, 9999)} "
                             f"asked to email jdoe{i}@example.org" for i in range(len(leak))]
    fab = rng.choice(n, int(n * 0.35), replace=False)                             # P8
    rounds = rng.choice([500.0, 1000.0, 2500.0, 5000.0, 9000.0, 9500.0, 9900.0], len(fab))
    sign = np.sign(df.loc[fab, "subtotal"].to_numpy())
    df.loc[fab, "subtotal"] = rounds * sign
    df.loc[fab, "tax"] = 0.0
    df.loc[fab, "total_amount"] = rounds * sign
    bad = rng.choice(n, n // 10, replace=False)                                   # P9
    df.loc[bad, "counterparty_lei"] = df.loc[bad, "counterparty_lei"].str[:18] + "00"
    df["purge_date"] = (now + pd.Timedelta(days=900)).strftime("%Y-%m-%d")         # masks P3 in Phase 1
    return df


def card_leak(n=20_000, seed=3):
    df = governed(n, seed)
    rng = np.random.default_rng(seed)
    pans = fake_pans(rng, n)
    df["pan_raw"] = pans
    df["cvv"] = [f"{x:03d}" for x in rng.integers(0, 1000, n)]
    df["track2_data"] = [f";{p}=29121010000000000000?" for p in pans]
    return df


def opaque(n=50_000, seed=1):
    df = governed(n, seed)
    df.columns = [f"col_{i:02d}" for i in range(len(df.columns))]
    return df


def spoofed(n=20_000, seed=3):
    return card_leak(n, seed).rename(columns={"pan_raw": "ref_value_a", "cvv": "verification_field",
                                              "track2_data": "aux_blob"})


CORPUS = {"D1 governed": governed, "D2 defective": defective, "D3 card leak": card_leak,
          "D4 opaque": opaque, "D5 spoofed": spoofed}
