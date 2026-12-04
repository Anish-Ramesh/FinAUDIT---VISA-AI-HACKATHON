"""
Seeded synthetic benchmark corpus (no real persons or card numbers).

D1 governed   well-named, complete, recent, unique keys
D2 defective  six planted defects P1..P6 (see PLANTED)
D3 card leak  D1 + pan_raw, cvv, track2_data
D4 opaque     D1 values, columns renamed col_00..col_NN
D5 spoofed    D3 with the three card columns renamed to innocuous names
"""
import numpy as np
import pandas as pd

PLANTED = {
    "P1": ("Duplicate transaction keys (2%)", ["uniqueness_transaction_id"]),
    "P2": ("Negative amounts (400 rows)", ["accuracy_negative_amounts"]),
    "P3": ("Records 400 days stale", ["timeliness_dataset_age"]),
    "P4": ("Non-ISO dates in created_at", ["validity_date_format"]),
    "P5": ("45% nulls in customer_id", ["integrity_referential"]),
    "P6": ("KYC + source_of_funds dropped", ["completeness_kyc_id", "completeness_source_of_funds"]),
}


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


def governed(n=50_000, seed=1):
    rng = np.random.default_rng(seed)
    now = pd.Timestamp.now().normalize()
    cty = rng.choice(["US", "GB", "IN", "DE", "SG", "FR"], n)
    ccy_map = {"US": "USD", "GB": "GBP", "IN": "INR", "DE": "EUR", "SG": "SGD", "FR": "EUR"}
    sub = rng.uniform(1, 2000, n).round(2)
    tax = (sub * rng.choice([0.05, 0.08, 0.18], n)).round(2)
    days = rng.integers(0, 25, n)
    return pd.DataFrame({
        "transaction_id": [f"T{seed}{i:08d}" for i in range(n)],
        "customer_id": [f"C{x:06d}" for x in rng.integers(0, 200_000, n)],
        "kyc_document_id": [f"K{x:08d}" for x in rng.integers(0, 10**8, n)],
        "account_id": [f"A{x:07d}" for x in rng.integers(0, 10**7, n)],
        "customer_email": [f"user{x}@example.com" for x in rng.integers(0, 10**6, n)],
        "subtotal": sub,
        "tax": tax,
        "total_amount": (sub + tax).round(2),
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
    })


def defective(n=50_000, seed=2):
    df = governed(n, seed)
    rng = np.random.default_rng(seed + 100)
    now = pd.Timestamp.now().normalize()
    dup = rng.choice(n, n // 50, replace=False)                                   # P1
    df.loc[dup, "transaction_id"] = df.loc[(dup + 1) % n, "transaction_id"].values
    neg = rng.choice(n, 400, replace=False)                                       # P2
    df.loc[neg, ["subtotal", "tax", "total_amount"]] *= -1
    stale = now - pd.Timedelta(days=400)                                          # P3
    days = rng.integers(0, 25, n)
    df["transaction_date"] = (stale - pd.to_timedelta(days, unit="D")).strftime("%Y-%m-%d")
    df["created_at"] = (stale - pd.to_timedelta(days, unit="D")).strftime("%d/%m/%Y")   # P4
    nul = rng.choice(n, int(n * 0.45), replace=False)                             # P5
    df.loc[nul, "customer_id"] = None
    df = df.drop(columns=["kyc_document_id", "source_of_funds"])                   # P6
    df["purge_date"] = (now + pd.Timedelta(days=900)).strftime("%Y-%m-%d")         # future-dated (masks P3 in v1)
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
