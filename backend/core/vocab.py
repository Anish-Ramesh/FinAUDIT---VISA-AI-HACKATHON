"""
Phase 2 — token-aware schema vocabulary.

Phase 1 matched regulatory concepts with unanchored substring regexes over
column names (``re.search("date|time", name)``). That produced the collisions
documented in the paper (``updated_by`` -> date, ``national_id`` -> country,
``designation`` -> country, ``mandate_id`` -> date).

Phase 2 splits every column name into tokens (on separators, camelCase and
digit boundaries) and matches whole tokens or ordered token phrases only.
"""
import re
from functools import lru_cache

_CAMEL_1 = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_2 = re.compile(r"([A-Z]+)([A-Z][a-z])")
_SPLIT = re.compile(r"[^A-Za-z0-9]+")
_ALPHA_NUM = re.compile(r"([A-Za-z])(\d)|(\d)([A-Za-z])")


@lru_cache(maxsize=4096)
def tokenize(name: str) -> tuple:
    """Split a column name into lowercase tokens.

    >>> tokenize("updatedBy")
    ('updated', 'by')
    >>> tokenize("Billing_Loc")
    ('billing', 'loc')
    >>> tokenize("track2_data")
    ('track', '2', 'data')
    """
    s = str(name)
    s = _CAMEL_2.sub(r"\1 \2", s)
    s = _CAMEL_1.sub(r"\1 \2", s)
    s = _ALPHA_NUM.sub(lambda m: f"{m.group(1) or m.group(3)} {m.group(2) or m.group(4)}", s)
    return tuple(t.lower() for t in _SPLIT.split(s) if t)


def _phrase_in(tokens: tuple, phrase: tuple) -> bool:
    n = len(phrase)
    return any(tokens[i:i + n] == phrase for i in range(len(tokens) - n + 1))


def matches(name: str, terms) -> bool:
    """True when the tokenised name contains any term.

    A term is either a single token (``"date"``) or a space-separated phrase
    (``"card number"``) that must appear as consecutive tokens. A term may also
    be a compact compound (``"creditcard"``) which is matched against the
    concatenation of adjacent tokens, so ``credit_card`` and ``CreditCard``
    both match ``creditcard``.
    """
    toks = tokenize(name)
    if not toks:
        return False
    joined = "".join(toks)
    for term in terms:
        parts = tuple(term.split())
        if len(parts) > 1:
            if _phrase_in(toks, parts):
                return True
        elif term in toks:
            return True
        elif len(term) >= 8 and term == joined:
            return True
    return False


# ---------------------------------------------------------------------------
# Concept vocabulary. Every rule resolves concepts through these sets, so the
# whole mapping surface of the engine is inspectable in one place.
# ---------------------------------------------------------------------------
CONCEPTS = {
    "identifier": {"id", "uuid", "guid", "ref", "reference", "key", "number", "no", "num",
                   "token", "code", "identifier"},
    "transaction_id": {"transaction id", "txn id", "tx id", "transaction ref", "txn ref",
                       "transaction uuid", "transactionid", "txnid", "payment id", "order id"},
    "amount": {"amount", "amt", "value", "price", "cost", "balance", "total", "principal",
               "exposure", "debit", "credit", "subtotal", "fee", "volume", "turnover"},
    "signed_amount": {"balance", "net", "adjustment", "refund", "delta", "change", "pnl",
                      "variance", "credit", "chargeback", "reversal"},
    "temporal": {"date", "time", "timestamp", "datetime", "ts", "dt", "period", "month", "year"},
    "event_verb": {"created", "updated", "modified", "posted", "settled", "processed",
                   "booked", "authorized", "authorised", "captured", "executed", "received",
                   "sent", "transaction", "txn", "value", "event", "logged", "recorded"},
    "event_suffix": {"at", "on", "date", "time", "ts", "dt", "timestamp"},
    "forward_dated": {"retention", "expires", "expiry", "expiration", "expire", "purge", "ttl",
                      "valid until", "deadline", "due", "maturity", "renewal", "scheduled",
                      "deleted", "archive"},
    "currency": {"currency", "curr", "ccy", "iso 4217"},
    "country": {"country", "cntry", "nation", "nationality", "iso 3166", "jurisdiction"},
    "address": {"address", "addr", "residency", "domicile", "street", "apt", "suite", "city",
                "town", "municipality", "province", "state", "region", "territory", "zip",
                "postal", "postcode", "post code", "country", "nation", "billing loc", "loc"},
    "kyc": {"kyc", "tax id", "tin", "ein", "ssn", "social security", "national id", "passport",
            "driver", "license", "licence", "dob", "birth", "nationality", "citizen", "govt id",
            "government id", "customer id", "client id", "customer", "client"},
    "kyc_strict": {"kyc", "tax id", "tin", "ein", "ssn", "social security", "national id",
                   "passport", "driver", "license", "licence", "dob", "birth", "govt id",
                   "government id", "kyc status", "kyc level"},
    "source_of_funds": {"source", "fund", "funds", "origin", "remitter", "beneficiary", "sender",
                        "salary", "income", "wealth", "employment", "occupation", "industry",
                        "business nature", "originator"},
    "audit": {"created", "updated", "audit", "log", "history", "version", "modified",
              "changed", "performed", "action", "accessor", "access"},
    "enhanced": {"device", "ip", "location", "geo", "lat", "lon", "latitude", "longitude",
                 "browser", "user agent", "useragent", "app", "session", "metadata"},
    "pii": {"email", "phone", "mobile", "ssn", "social", "name", "address", "birth", "dob",
            "gender", "sex", "race", "ethnic", "ethnicity", "health", "genetic", "biometric",
            "political", "union", "religion", "passport", "national id"},
    "special_category": {"health", "hiv", "genetic", "biometric", "political", "union",
                         "religion", "religious", "race", "ethnic", "ethnicity", "sexual",
                         "orientation", "diagnosis", "medical"},
    "consent": {"consent", "opt in", "optin", "legal", "contract", "agreement", "terms",
                "policy", "basis", "lawful basis", "purpose"},
    "purpose": {"purpose", "processing purpose", "consent", "lawful basis", "basis"},
    "retention": {"retention", "expires", "ttl", "deleted", "archive", "purge", "deletion",
                  "expiry"},
    "access_log": {"audit", "log", "updated by", "modified by", "access", "accessor", "viewer",
                   "changed by", "performed by"},
    "credential": {"password", "passwd", "pwd", "secret", "credential", "credentials",
                   "api key", "apikey", "private key", "ssn", "pin"},
    "pan": {"pan", "creditcard", "credit card", "card number", "cardnumber", "card num",
            "card no", "primary account number", "primary account", "cc number", "ccnum",
            "cc num"},
    "card_any": {"pan", "card", "primary account", "track", "expiry", "expiration", "cvv",
                 "cvc", "chip", "magnetic"},
    "cvv": {"cvv", "cvc", "cvv2", "cvc2", "cid", "cav", "cav2", "csc", "security code"},
    "track": {"track 1", "track 2", "track1", "track2", "track data", "magnetic", "stripe",
              "chip data", "magstripe"},
    "masked": {"masked", "mask", "token", "tokenized", "tokenised", "hash", "hashed",
               "encrypted", "cipher", "last 4", "last4", "truncated"},
    "raw": {"raw", "plain", "plaintext", "clear", "cleartext", "full"},
    "fraud": {"fraud", "avs", "cvv resp", "cvv result", "risk", "ip", "device", "fingerprint",
              "geo", "velocity", "score"},
    "trace": {"trace", "correlation", "uuid", "ref id", "session", "request id", "stan",
              "rrn", "trace id", "correlation id"},
    "account_link": {"customer id", "account id", "wallet id", "iban", "sort code",
                     "routing num", "routing number", "counterparty", "account number",
                     "beneficiary id", "merchant id"},
    "security_ctrl": {"token", "encrypted", "key id", "cipher", "access level", "acl", "role",
                      "permission", "hash"},
    "ledger": {"gl", "ledger", "book", "accounting", "reconcile", "reconciled",
               "reconciliation", "gl code", "journal"},
    "status": {"status", "state", "stage", "outcome", "result"},
    "name": {"name", "first name", "last name", "full name", "surname", "given name",
             "holder name", "cardholder name"},
    "lei": {"lei", "legal entity identifier", "lei code", "counterparty lei", "issuer lei"},
    "free_text": {"note", "notes", "description", "desc", "comment", "comments", "memo", "remark",
                  "remarks", "narrative", "narration", "details", "message", "reason", "free text",
                  "freetext", "instructions", "reference text"},
    "txn_type": {"transaction type", "txn type", "type", "kind", "direction", "debit credit", "dr cr",
                 "drcr", "is refund", "refund flag", "entry type", "side", "flow", "category"},
    "ticker": {"ticker", "symbol", "stock symbol", "issuer ticker"},
    "total": {"total", "gross", "grand total", "amount total"},
    "component": {"subtotal", "net", "tax", "vat", "fee", "fees", "tip", "shipping",
                  "surcharge", "discount", "gst"},
}


# Row labels that legitimately carry a negative amount (refunds, reversals, outflows)
SIGNED_ROW_LABELS = frozenset({
    "refund", "refunded", "credit", "cr", "reversal", "reversed", "chargeback", "return", "returned",
    "adjustment", "debit", "dr", "withdrawal", "outflow", "void", "voided", "credit_note", "credit note",
    "true", "1", "yes", "y",
})

# Tokens that veto a concept even when a concept token is present
# (``ip_address`` is not a postal address, ``tax_id`` is not a monetary amount).
EXCLUDE = {
    "address": {"ip", "email", "mail", "mac", "wallet", "web", "url", "memory"},
    "amount": {"id", "score", "rate", "ratio", "pct", "percent", "percentage", "lat", "lon",
               "latitude", "longitude", "probability", "count", "code"},
    "identifier": {"date", "time", "amount", "score"},
}


def matches_concept(name: str, concept: str) -> bool:
    if not matches(name, CONCEPTS[concept]):
        return False
    veto = EXCLUDE.get(concept)
    return not (veto and any(t in veto for t in tokenize(name)))


def is_event_time(name: str) -> bool:
    """A column describing *when something happened* (not a forward date)."""
    toks = tokenize(name)
    if matches(name, CONCEPTS["forward_dated"]):
        return False
    if matches(name, CONCEPTS["temporal"]):
        return True
    # created_at, settled_on, posted_ts — verb + temporal suffix
    return (any(t in CONCEPTS["event_verb"] for t in toks)
            and any(t in CONCEPTS["event_suffix"] for t in toks[1:]))


# ---------------------------------------------------------------------------
# ISO reference data used by the value-level detectors.
# ---------------------------------------------------------------------------
ISO_4217 = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP
BYN BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP
GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR
KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK
MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR
SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS
UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL
""".split())

ISO_3166_ALPHA2 = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR
BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ
EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW
GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY
KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV
MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY
QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG
TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
""".split())

# Primary currency for the most common jurisdictions — used for the
# currency/country consistency rule. Countries outside this map are skipped
# (counted as "not checkable", never as a violation).
COUNTRY_CURRENCY = {
    "US": "USD", "GB": "GBP", "IN": "INR", "JP": "JPY", "CN": "CNY", "CA": "CAD", "AU": "AUD",
    "NZ": "NZD", "CH": "CHF", "SG": "SGD", "HK": "HKD", "AE": "AED", "SA": "SAR", "ZA": "ZAR",
    "BR": "BRL", "MX": "MXN", "KR": "KRW", "SE": "SEK", "NO": "NOK", "DK": "DKK", "PL": "PLN",
    "RU": "RUB", "TR": "TRY", "ID": "IDR", "MY": "MYR", "TH": "THB", "PH": "PHP", "VN": "VND",
    "NG": "NGN", "KE": "KES", "EG": "EGP", "PK": "PKR", "BD": "BDT", "LK": "LKR", "IL": "ILS",
    "DE": "EUR", "FR": "EUR", "IT": "EUR", "ES": "EUR", "NL": "EUR", "BE": "EUR", "AT": "EUR",
    "IE": "EUR", "PT": "EUR", "FI": "EUR", "GR": "EUR", "LU": "EUR", "SK": "EUR", "SI": "EUR",
    "EE": "EUR", "LV": "EUR", "LT": "EUR", "CY": "EUR", "MT": "EUR", "HR": "EUR",
}
