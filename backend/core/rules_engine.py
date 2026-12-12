"""
FinAUDIT deterministic rules engine — Phase 2.

The 60 Phase 1 rule identifiers and weights are kept so results stay comparable
(Phase 2.1 adds six value-level rules: free-text PII x2, PAN in free text,
Benford anomaly, and LEI validity x2 — 66 in total),
with five structural changes that close the gaps the paper measured:

1. Token-aware concept resolution (``core.vocab``) replaces substring regexes,
   removing the name collisions (updated_by, national_id, designation, ...).
2. Concepts resolve from *names or values*: a column of Luhn-valid 16-digit
   numbers is a PAN whatever it is called, a column of parseable dates is
   temporal even if it is called ``col_07``.
3. Every rule declares an explicit ``dimension`` (no more prefix collapse on
   the specialised standards) and a ``kind`` (presence / distribution /
   prohibition / value).
4. Rules whose evidence is not observable in the projection return
   ``assessable = False`` and are removed from the score denominator instead
   of passing unconditionally. Coverage is reported with every score.
5. Presence rules require the matched column to be *populated*, so an empty
   ``consent_flag`` no longer satisfies lawful basis.

Every rule is still a pure function of the projection M = pi(D).
"""
from datetime import datetime

from core.vocab import CONCEPTS, EXCLUDE, is_event_time, matches, matches_concept, tokenize

STANDARDS = ["General Transaction", "GDPR", "Visa CEDP", "AML / FATF", "PCI DSS", "Basel II / III"]

POPULATED_MAX_NULL = 50.0   # a presence column must be at least half populated
FRESHNESS_SLA_DAYS = 30


def resolve_standard(standard: str) -> str:
    s = (standard or "").upper()
    if "GDPR" in s:
        return "GDPR"
    if "VISA" in s or "CEDP" in s:
        return "Visa CEDP"
    if "AML" in s or "FATF" in s:
        return "AML / FATF"
    if "PCI" in s:
        return "PCI DSS"
    if "BASEL" in s:
        return "Basel II / III"
    return "General Transaction"


BENFORD_NONCONFORMITY = 0.015   # Nigrini first-digit MAD thresholds
BENFORD_CLOSE = 0.006


def severity_of(rule: dict) -> str:
    """blocker: a prohibition; critical: heavy security/privacy rule; major/minor otherwise."""
    if rule.get("kind") == "prohibition":
        return "blocker"
    if rule.get("dimension") in ("security", "privacy") and rule.get("weight", 0) >= 4:
        return "critical"
    return "major" if rule.get("weight", 0) >= 4 else "minor"


class RulesEngine:
    def __init__(self, metadata: dict, baseline: dict | None = None, aliases: dict | None = None):
        self.metadata = metadata or {}
        self.columns = self.metadata.get("columns", {}) or {}
        self.total_rows = int(self.metadata.get("total_rows", 0) or 0)
        self.checks = self.metadata.get("dataset_checks", {}) or {}
        self.baseline = baseline
        # analyst-confirmed semantic mappings {column: concept} (human-in-the-loop)
        self.aliases = {c: a for c, a in (aliases or {}).items() if c in self.columns and a in CONCEPTS}
        self._cache = {}

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------
    def run_compliance(self, standard: str = "General Transaction") -> dict:
        std = resolve_standard(standard)
        rules = {
            "GDPR": self.run_gdpr,
            "Visa CEDP": self.run_visa_cedp,
            "AML / FATF": self.run_aml_fatf,
            "PCI DSS": self.run_pci_dss,
            "Basel II / III": self.run_basel,
        }.get(std, self.run_general)()
        for r in rules.values():
            r["severity"] = severity_of(r)
        return rules

    def run_all(self) -> dict:
        return {s: self.run_compliance(s) for s in STANDARDS}

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _rule(dimension, weight, score, passed, details, *, kind="presence",
              evidence="name", columns=None, assessable=True):
        score = float(max(0.0, min(100.0, round(score, 2)))) if assessable else None
        return {
            "score": score,
            "weight": weight,
            "passed": bool(passed) if assessable else None,
            "assessable": assessable,
            "dimension": dimension,
            "kind": kind,
            "evidence": evidence,
            "columns": list(columns or [])[:12],
            "details": details,
        }

    @classmethod
    def _na(cls, dimension, weight, details, kind="presence"):
        return cls._rule(dimension, weight, 0, False, details, kind=kind,
                         evidence="none", assessable=False)

    def _stat(self, col, key, default=None):
        return self.columns.get(col, {}).get(key, default)

    def by_name(self, concept, populated=False):
        cols = [c for c in self.columns if matches_concept(c, concept)]
        cols += [c for c, a in self.aliases.items() if a == concept and c not in cols]
        if populated:
            cols = [c for c in cols if self._stat(c, "null_percentage", 100) < POPULATED_MAX_NULL]
        return cols

    def by_value(self, concept):
        """Columns whose *values* (via in-boundary detectors) imply a concept."""
        key = ("value", concept)
        if key in self._cache:
            return self._cache[key]
        out = []
        n = max(self.total_rows, 1)
        for c, s in self.columns.items():
            if concept == "temporal":
                ok = s.get("date_like_match_percentage", 0) >= 80 or "datetime" in s.get("dtype", "")
                ok = ok and not matches(c, CONCEPTS["forward_dated"])
            elif concept == "pan":
                ok = s.get("pan_luhn_match_percentage", 0) >= 50
            elif concept == "track":
                ok = s.get("track_data_match_percentage", 0) >= 50
            elif concept == "currency":
                ok = s.get("iso4217_valid_percentage", 0) >= 95 and s.get("unique_count", 999) <= 200
            elif concept == "country":
                ok = (s.get("iso3166_valid_percentage", 0) >= 95 and s.get("unique_count", 999) <= 260
                      and s.get("iso4217_valid_percentage", 0) < 50)
            elif concept == "email":
                ok = s.get("email_match_percentage", 0) >= 80
            elif concept == "amount":
                ok = (s.get("is_numeric") and s.get("fractional_percentage", 0) >= 20
                      and s.get("unique_count", 0) / n < 0.999
                      and not any(t in EXCLUDE["amount"] for t in tokenize(c)))
            elif concept == "lei":
                ok = s.get("lei_shape_percentage", 0) >= 80
            elif concept == "free_text":
                ok = (s.get("mean_length", 0) >= 20 and s.get("whitespace_percentage", 0) >= 50
                      and s.get("unique_count", 0) / n >= 0.3)
            elif concept == "identifier":
                ok = (s.get("unique_count", 0) / n >= 0.99 and s.get("null_percentage", 100) == 0
                      and not s.get("fractional_percentage", 0)
                      and s.get("date_like_match_percentage", 0) < 50 and n >= 10)
            else:
                ok = False
            if ok:
                out.append(c)
        self._cache[key] = out
        return out

    def resolve(self, concept, populated=False):
        """Union of name and value evidence: returns (columns, evidence_label)."""
        if concept == "temporal":
            names = [c for c in self.columns if is_event_time(c)]
            names += [c for c, a in self.aliases.items() if a == "temporal" and c not in names]
            if populated:
                names = [c for c in names if self._stat(c, "null_percentage", 100) < POPULATED_MAX_NULL]
        else:
            names = self.by_name(concept, populated)
        values = [c for c in self.by_value(concept) if c not in names]
        if populated:
            values = [c for c in values if self._stat(c, "null_percentage", 100) < POPULATED_MAX_NULL]
        cols = names + values
        if any(self.aliases.get(c) == concept for c in names):
            ev = "mapping" if not values else "mapping+value"
        elif names and values:
            ev = "name+value"
        elif values:
            ev = "value"
        elif names:
            ev = "name"
        else:
            ev = "none"
        return cols, ev

    def _presence(self, key_dim, weight, concept, details, *, fail_score=0, strict_concept=None):
        cols, ev = self.resolve(strict_concept or concept, populated=True)
        ok = bool(cols)
        return self._rule(key_dim, weight, 100 if ok else fail_score, ok,
                          details if ok else f"{details} - not found or not populated",
                          evidence=ev, columns=cols)

    def _non_null(self, cols):
        if not cols:
            return 0.0
        return sum(100 - self._stat(c, "null_percentage", 100) for c in cols) / len(cols)

    def _raw_pan_columns(self):
        """Columns holding unmasked card numbers, by name and by Luhn evidence."""
        raw, evidence = [], set()
        for c in self.by_name("pan"):
            if matches(c, CONCEPTS["masked"]) and not matches(c, CONCEPTS["raw"]):
                continue
            s = self.columns[c]
            luhn = s.get("pan_luhn_match_percentage")
            masked = s.get("masked_pan_match_percentage", 0)
            if luhn is None:  # no value evidence (all null / suppressed) — name stands
                raw.append(c)
                evidence.add("name")
            elif luhn >= 10:
                raw.append(c)
                evidence.update({"name", "value"})
            elif masked >= 80 or s.get("mean_entropy", 0) >= 3.0:
                continue  # value evidence of masking / tokenisation
            elif matches(c, CONCEPTS["raw"]):
                raw.append(c)
                evidence.add("name")
        for c in self.by_value("pan"):
            if c not in raw:
                raw.append(c)
                evidence.add("value")
        label = "name+value" if len(evidence) == 2 else (evidence.pop() if evidence else "value")
        return raw, label

    def _event_time_columns(self):
        cols = [c for c in self.columns if is_event_time(c) and "max_date" in self.columns[c]]
        for c in self.by_value("temporal"):
            if c not in cols and "max_date" in self.columns[c]:
                cols.append(c)
        return cols

    def _age_rule(self, dimension, weight, details_prefix):
        cols = self._event_time_columns()
        if not cols:
            return self._na(dimension, weight, "No event-time column with parseable dates",
                            kind="distribution")
        past = [self.columns[c].get("max_past_date") for c in cols]
        past = [p for p in past if p]
        if not past:
            return self._rule(dimension, weight, 0, False,
                              "All event timestamps are in the future", kind="distribution",
                              evidence="value", columns=cols)
        newest = max(datetime.fromisoformat(p) for p in past)
        days = (datetime.now() - newest).days
        score = 100 if days <= FRESHNESS_SLA_DAYS else max(0, 100 - (days - FRESHNESS_SLA_DAYS))
        return self._rule(dimension, weight, score, score > 80,
                          f"{details_prefix}: newest event {days} days old (SLA {FRESHNESS_SLA_DAYS}); "
                          f"forward-dated columns excluded", kind="distribution",
                          evidence="value", columns=cols)

    def _negative_amount_rule(self, dimension, weight, concept_cols=None):
        cols = concept_cols if concept_cols is not None else self.resolve("amount")[0]
        cols = [c for c in cols if self._stat(c, "is_numeric")
                and not matches(c, CONCEPTS["signed_amount"])]
        if not cols:
            return self._na(dimension, weight, "No unsigned monetary column to test", kind="value")
        ctx = self.checks.get("negative_context") or {}
        unexplained = ctx.get("unexplained_negatives") or {}
        if ctx and any(c in unexplained for c in cols):
            raw = sum(self._stat(c, "negative_count", 0) for c in cols)
            neg = sum(unexplained.get(c, self._stat(c, "negative_count", 0)) for c in cols)
            note = (f"{neg} negative values not explained by '{ctx['type_column']}' "
                    f"({raw - neg} refund/credit/reversal rows accepted)")
        else:
            neg = sum(self._stat(c, "negative_count", 0) for c in cols)
            note = f"{neg} negative values in unsigned amount columns (zero and signed/refund columns allowed)"
        rate = neg / max(self.total_rows * len(cols), 1)
        return self._rule(dimension, weight, 100 * (1 - min(1.0, rate * 20)), neg == 0, note,
                          kind="value", evidence="value", columns=cols)

    def _arithmetic_rule(self, dimension, weight):
        checks = self.checks.get("arithmetic_checks") or []
        if not checks:
            return self._na(dimension, weight, "No total/component column set to reconcile",
                            kind="value")
        rows = sum(c["rows_checked"] for c in checks) or 1
        bad = sum(c["violations"] for c in checks)
        rate = bad / rows
        cols = [c["target"] for c in checks]
        return self._rule(dimension, weight, 100 * (1 - min(1.0, rate * 10)), rate <= 0.001,
                          f"{bad} of {rows} rows fail total = sum(components)",
                          kind="value", evidence="value", columns=cols)

    def _primary_id(self):
        ids = [c for c in self.by_name("identifier") if not matches(c, CONCEPTS["account_link"])]
        txn = self.by_name("transaction_id")
        ranked = txn + [c for c in ids if c not in txn]
        ranked += [c for c in self.by_value("identifier") if c not in ranked]
        return ranked[0] if ranked else None

    def _foreign_keys(self, pk):
        out = []
        for c in self.columns:
            toks = tokenize(c)
            if c == pk or len(toks) < 2:
                continue
            if toks[-1] in {"id", "ref"} and "transaction" not in toks and "txn" not in toks:
                out.append(c)
        return out

    MAP_CONCEPTS = ("identifier", "amount", "temporal", "currency", "country", "address", "kyc_strict",
                    "pii", "pan", "cvv", "track", "masked", "consent", "retention", "audit",
                    "source_of_funds", "account_link", "trace", "fraud", "ledger", "status", "lei",
                    "free_text", "txn_type")

    def column_map(self) -> dict:
        """Per-column concept assignments with the evidence that produced them."""
        out = {c: {"concepts": {}, "sensitive": False} for c in self.columns}
        for concept in self.MAP_CONCEPTS:
            if concept == "temporal":
                names = [c for c in self.columns if is_event_time(c)]
            else:
                names = self.by_name(concept)
            values = self.by_value(concept) if concept in {"temporal", "pan", "track", "currency", "country",
                                                           "amount", "identifier", "lei", "free_text"} else []
            for c in set(names) | set(values):
                ev = "name+value" if c in names and c in values else ("name" if c in names else "value")
                if self.aliases.get(c) == concept:
                    ev = "mapping"
                out[c]["concepts"][concept] = ev
        raw, _ = self._raw_pan_columns()
        for c in self.columns:
            flags = []
            if c in raw:
                flags.append("raw_pan")
            if matches(c, CONCEPTS["cvv"]):
                flags.append("cvv")
            if c in self.by_value("track") or matches(c, CONCEPTS["track"]):
                flags.append("track_data")
            if matches(c, CONCEPTS["special_category"]):
                flags.append("special_category")
            if matches(c, CONCEPTS["credential"]):
                flags.append("credential")
            if self._stat(c, "freetext_pii_percentage", 0) > 0 and c in self._free_text_columns():
                flags.append("pii_in_text")
            out[c]["flags"] = flags
            out[c]["sensitive"] = bool(flags)
        return out

    # ---- Phase 2.1 shared checks -------------------------------------------
    def _free_text_columns(self):
        cols = [c for c in self.by_name("free_text") if self._stat(c, "freetext_pii_percentage") is not None]
        cols += [c for c in self.by_value("free_text") if c not in cols
                 and self._stat(c, "freetext_pii_percentage") is not None
                 and not matches_concept(c, "pii") and c not in self.by_value("email")]
        return cols

    def _free_text_pii_rule(self, dimension, weight, kinds=("ssn", "iban", "email", "card")):
        cols = self._free_text_columns()
        if not cols:
            return self._na(dimension, weight, "No free-text column (notes, description, memo ...)", kind="value")
        hits = {c: sum(self._stat(c, f"freetext_{k}_percentage", 0) for k in kinds) for c in cols}
        worst = max(hits.values())
        bad = [c for c, h in hits.items() if h > 0]
        what = "/".join(k.upper() if k != "email" else "e-mail" for k in kinds)
        return self._rule(dimension, weight, max(0.0, 100 - worst * 10), not bad,
                          f"{what} found inside free text: " + ", ".join(f"{c} ({hits[c]:.1f}%)" for c in bad[:3])
                          if bad else f"No {what} detected inside free-text fields",
                          kind="value", evidence="value", columns=bad or cols)

    def _lei_rule(self, dimension, weight):
        cols = list(dict.fromkeys(self.by_name("lei") + self.by_value("lei")))
        cols = [c for c in cols if self._stat(c, "lei_shape_percentage") is not None]
        if not cols:
            return self._na(dimension, weight, "No legal entity identifier (LEI) column", kind="value")
        valid = min(self._stat(c, "lei_valid_percentage", 0) for c in cols)
        reg = (self.metadata.get("reference_checks") or {}).get("lei") or {}
        details = f"{valid:.1f}% of LEIs pass the ISO 17442 / ISO 7064 check digits"
        score, ok = valid, valid >= 99
        if reg.get("status") == "ok" and reg.get("checked"):
            active = reg.get("active", 0) / reg["checked"] * 100
            score = min(score, active)
            ok = ok and active >= 95
            details += f"; {active:.0f}% of {reg['checked']} distinct LEIs active in GLEIF"
        elif reg.get("status"):
            details += f"; registry check: {reg['status'].replace('_', ' ')}"
        return self._rule(dimension, weight, score, ok, details, kind="value", evidence="value", columns=cols)

    def _benford_rule(self, dimension, weight):
        cols = [c for c in self.resolve("amount")[0] if self._stat(c, "benford_mad") is not None]
        if not cols:
            return self._na(dimension, weight, "Needs an amount column with at least 300 non-zero values",
                            kind="distribution")
        mads = {c: self._stat(c, "benford_mad") for c in cols}
        worst = max(mads, key=mads.get)
        mad = mads[worst]
        band = ("close conformity" if mad <= BENFORD_CLOSE else "acceptable" if mad <= 0.012
                else "marginal" if mad <= BENFORD_NONCONFORMITY else "nonconformity")
        score = 100 if mad <= BENFORD_CLOSE else max(0.0, 100 - (mad - BENFORD_CLOSE) / 0.024 * 100)
        return self._rule(dimension, weight, score, mad <= BENFORD_NONCONFORMITY,
                          f"First-digit Benford MAD {mad:.4f} on '{worst}' ({band}; n={self._stat(worst, 'benford_n')})",
                          kind="distribution", evidence="value", columns=cols)

    # ------------------------------------------------------------------
    # General Transaction (30 rules, weight 100)
    # ------------------------------------------------------------------
    def run_general(self):
        r = {}
        r.update(self.check_completeness())
        r.update(self.check_validity())
        r.update(self.check_accuracy())
        r.update(self.check_uniqueness())
        r.update(self.check_consistency())
        r.update(self.check_timeliness())
        r.update(self.check_integrity())
        r.update(self.check_security())
        return r

    def check_completeness(self):
        r = {}
        found, evs, cols = [], set(), []
        for concept in ("identifier", "amount", "temporal"):
            cs, ev = self.resolve(concept)
            found.append(bool(cs))
            cols += cs
            if ev != "none":
                evs.update(ev.split("+"))
        s1 = sum(found) / 3 * 100
        r["completeness_mandatory_columns"] = self._rule(
            "completeness", 4, s1, s1 == 100,
            f"{sum(found)}/3 mandatory concepts (identifier, amount, event time) present",
            evidence="+".join(sorted(evs)) or "none", columns=cols)

        nn = self._non_null(cols)
        r["completeness_mandatory_nulls"] = self._rule(
            "completeness", 4, nn, nn > 95, f"Mandatory fields {nn:.1f}% non-null (threshold 95%)",
            kind="distribution", evidence="value", columns=cols)

        addr = self.by_name("address")
        if addr:
            a = self._non_null(addr)
            r["completeness_address"] = self._rule(
                "completeness", 3, a, a > 90, f"Address fields {a:.1f}% populated",
                kind="distribution", evidence="name+value", columns=addr)
        else:
            r["completeness_address"] = self._na("completeness", 3, "No address fields in scope")

        r["completeness_kyc_id"] = self._presence("completeness", 5, "kyc_strict",
                                                  "Dedicated KYC identifier present")
        r["completeness_source_of_funds"] = self._presence("completeness", 3, "source_of_funds",
                                                           "Source-of-funds attribute present")
        audit_cols, ev = self.resolve("audit", populated=True)
        r["completeness_audit_trail"] = self._rule(
            "completeness", 2, 100 if audit_cols else 0, bool(audit_cols),
            "Audit-trail columns present" if audit_cols else "No audit-trail columns",
            evidence=ev, columns=audit_cols)
        r["completeness_enhanced_data"] = self._presence("completeness", 1, "enhanced",
                                                         "Enhanced (device/geo/session) data present")
        return r

    def check_validity(self):
        r = {}
        dcols = [c for c in self.resolve("temporal")[0]
                 if "datetime" in self._stat(c, "dtype", "") or self._stat(c, "date_like_match_percentage") is not None]
        if dcols:
            vals = [100.0 if "datetime" in self._stat(c, "dtype", "")
                    else self._stat(c, "iso_date_match_percentage", 0) for c in dcols]
            s = sum(vals) / len(vals)
            worst = [c for c, v in zip(dcols, vals) if v <= 90]
            r["validity_date_format"] = self._rule(
                "validity", 4, s, s > 90 and not worst,
                f"ISO-8601 conformance {s:.1f}%" + (f"; non-ISO: {', '.join(worst[:3])}" if worst else ""),
                kind="value", evidence="value", columns=dcols)
        else:
            r["validity_date_format"] = self._na("validity", 4, "No date columns", kind="value")

        cur, _ = self.resolve("currency")
        cur = [c for c in cur if self._stat(c, "iso4217_valid_percentage") is not None]
        if cur:
            live = all(self._stat(c, "iso4217_active_percentage") is not None for c in cur)
            key = "iso4217_active_percentage" if live else "iso4217_valid_percentage"
            s = sum(self._stat(c, key, 0) for c in cur) / len(cur)
            r["validity_currency_code"] = self._rule(
                "validity", 3, s, s > 95,
                f"{s:.1f}% " + ("currently traded currencies (live reference list)" if live
                                else "valid ISO-4217 codes"), kind="value", evidence="value", columns=cur)
        else:
            r["validity_currency_code"] = self._na("validity", 3, "No currency column", kind="value")

        cty = [c for c in self.resolve("country")[0] if self._stat(c, "iso3166_valid_percentage") is not None]
        if cty:
            s = sum(self._stat(c, "iso3166_valid_percentage", 0) for c in cty) / len(cty)
            r["validity_country_code"] = self._rule("validity", 3, s, s > 95,
                                                    f"{s:.1f}% valid ISO-3166 alpha-2 codes",
                                                    kind="value", evidence="value", columns=cty)
        else:
            r["validity_country_code"] = self._na("validity", 3, "No country column", kind="value")

        names = [c for c in self.by_name("name") if self._stat(c, "contains_digit_percentage") is not None]
        if names:
            dig = sum(self._stat(c, "contains_digit_percentage", 0) for c in names) / len(names)
            r["validity_name_pattern"] = self._rule("validity", 3, 100 - dig, dig < 1,
                                                    f"{dig:.2f}% of name values contain digits",
                                                    kind="value", evidence="value", columns=names)
        else:
            r["validity_name_pattern"] = self._na("validity", 3, "No personal-name column", kind="value")

        text = [c for c, s in self.columns.items() if s.get("max_length") is not None]
        if text:
            over = [c for c in text if self._stat(c, "max_length", 0) > (100 if c in names else 255)]
            s = 100 * (1 - len(over) / len(text))
            r["validity_field_length"] = self._rule("validity", 2, s, not over,
                                                    f"{len(over)} text column(s) exceed length bounds",
                                                    kind="value", evidence="value", columns=over or text)
        else:
            r["validity_field_length"] = self._na("validity", 2, "No text columns", kind="value")

        email = self.by_name("pii")
        email = [c for c in email if matches(c, {"email"})] + [c for c in self.by_value("email")
                                                             if not matches(c, {"email"})]
        phone = [c for c in self.columns if matches(c, {"phone", "mobile"})
                 and self._stat(c, "phone_match_percentage") is not None]
        rx = [(c, self._stat(c, "email_match_percentage", 0)) for c in email
              if self._stat(c, "email_match_percentage") is not None]
        rx += [(c, self._stat(c, "phone_match_percentage", 0)) for c in phone]
        if rx:
            s = sum(v for _, v in rx) / len(rx)
            r["validity_regex_conformity"] = self._rule("validity", 2, s, s > 90,
                                                        f"Email/phone pattern conformity {s:.1f}%",
                                                        kind="value", evidence="value",
                                                        columns=[c for c, _ in rx])
        else:
            r["validity_regex_conformity"] = self._na("validity", 2, "No email/phone columns", kind="value")

        amt = self.by_name("amount")
        if amt:
            bad = [c for c in amt if not self._stat(c, "is_numeric")
                   and self._stat(c, "numeric_text_percentage", 0) >= 95]
            s = 100 * (1 - len(bad) / len(amt))
            r["validity_schema_type"] = self._rule("validity", 1, s, not bad,
                                                   f"{len(bad)} monetary column(s) stored as text",
                                                   kind="value", evidence="value", columns=bad or amt)
        else:
            r["validity_schema_type"] = self._na("validity", 1, "No monetary column", kind="value")
        return r

    def check_accuracy(self):
        r = {}
        dcols = [c for c in self.columns if "impossible_date_count" in self.columns[c]]
        if dcols:
            bad = sum(self._stat(c, "impossible_date_count", 0) + self._stat(c, "pre_1900_count", 0)
                      for c in dcols)
            bad += sum(self._stat(c, "future_date_count", 0) for c in dcols if is_event_time(c))
            rate = bad / max(self.total_rows * len(dcols), 1)
            r["accuracy_impossible_date"] = self._rule(
                "accuracy", 4, 100 * (1 - min(1.0, rate * 10)), rate <= 0.001,
                f"{bad} impossible, pre-1900 or future-dated event values", kind="value",
                evidence="value", columns=dcols)
        else:
            r["accuracy_impossible_date"] = self._na("accuracy", 4, "No parseable date columns", kind="value")
        r["accuracy_negative_amounts"] = self._negative_amount_rule("accuracy", 5)
        r["accuracy_arithmetic"] = self._arithmetic_rule("accuracy", 4)
        high = [c for c, s in self.columns.items() if s.get("null_percentage", 0) > 90]
        s = max(0, 100 - len(high) * 10)
        r["accuracy_null_clusters"] = self._rule("accuracy", 2, s, s > 80,
                                                 f"{len(high)} column(s) more than 90% null",
                                                 kind="distribution", evidence="value", columns=high)
        return r

    def check_uniqueness(self):
        r = {}
        pk = self._primary_id()
        if pk and self.total_rows:
            u = self._stat(pk, "unique_count", 0)
            s = 100.0 if u >= self.total_rows else u / self.total_rows * 100
            r["uniqueness_transaction_id"] = self._rule(
                "uniqueness", 5, s, s > 99, f"'{pk}': {u} unique of {self.total_rows}",
                kind="distribution", evidence="value", columns=[pk])
        else:
            r["uniqueness_transaction_id"] = self._na("uniqueness", 5, "No transaction identifier",
                                                      kind="distribution")
        dup = self.checks.get("duplicate_row_count")
        if dup is not None and self.total_rows:
            s = 100 * (1 - dup / self.total_rows)
            r["uniqueness_composite_key"] = self._rule("uniqueness", 3, s, dup == 0,
                                                       f"{dup} fully duplicated rows", kind="value",
                                                       evidence="value")
        else:
            r["uniqueness_composite_key"] = self._na("uniqueness", 3, "Row-level duplicate count unavailable",
                                                     kind="value")
        id_like = set(self.by_name("identifier") + self.by_name("transaction_id") + self.by_value("identifier"))
        keys = [c for c, s in self.columns.items()
                if c in id_like and s.get("unique_count") == self.total_rows and s.get("null_count", 1) == 0
                and not s.get("fractional_percentage") and s.get("date_like_match_percentage", 0) < 50]
        if self.total_rows:
            r["uniqueness_primary_key"] = self._rule(
                "uniqueness", 2, 100 if keys else 0, bool(keys),
                f"Entity key candidate(s): {', '.join(keys[:3])}" if keys else "No fully unique, non-null key",
                kind="distribution", evidence="value", columns=keys)
        else:
            r["uniqueness_primary_key"] = self._na("uniqueness", 2, "Empty dataset", kind="distribution")
        return r

    def check_consistency(self):
        r = {}
        status = [c for c in self.by_name("status") if "label_variant_count" in self.columns[c]]
        if status:
            v = sum(self._stat(c, "label_variant_count", 0) for c in status)
            r["consistency_status_mismatch"] = self._rule(
                "consistency", 4, 100 if v == 0 else max(0, 100 - 25 * v), v == 0,
                f"{v} inconsistent label variant(s) (e.g. 'Settled' vs 'SETTLED')",
                kind="value", evidence="value", columns=status)
        else:
            r["consistency_status_mismatch"] = self._na("consistency", 4, "No categorical status column",
                                                        kind="value")
        cc = self.checks.get("currency_country_check")
        if cc and cc.get("rows_checked"):
            rate = cc["mismatches"] / cc["rows_checked"]
            r["consistency_currency_country"] = self._rule(
                "consistency", 3, 100 * (1 - rate), rate <= 0.01,
                f"{cc['mismatches']} of {cc['rows_checked']} rows: currency not the country's currency",
                kind="value", evidence="value", columns=[cc["currency_column"], cc["country_column"]])
        else:
            r["consistency_currency_country"] = self._na("consistency", 3,
                                                         "No currency/country pair to cross-check",
                                                         kind="value")
        if self.baseline:
            from services.drift import compute_drift
            d = compute_drift(self.baseline, self.metadata)
            sens = d.get("new_sensitive", []) + d.get("newly_sensitive", [])
            bad = len(d["removed"]) + len(d["type_changed"]) + len(sens)
            r["consistency_schema_drift"] = self._rule(
                "consistency", 3, max(0, 100 - 20 * bad), bad == 0,
                f"vs baseline: {len(d['removed'])} removed, {len(d['type_changed'])} retyped, "
                f"{len(d['added'])} added column(s)" + (f"; new sensitive data in {', '.join(sens[:3])}" if sens else ""),
                kind="distribution", evidence="value", columns=d["removed"] + d["type_changed"] + sens)
        else:
            r["consistency_schema_drift"] = self._na("consistency", 3,
                                                     "Needs a baseline profile (use Drift tab)",
                                                     kind="distribution")
        return r

    def check_timeliness(self):
        r = {"timeliness_dataset_age": self._age_rule("timeliness", 4, "Dataset recency")}
        cols = [c for c in self._event_time_columns() if self._stat(c, "future_date_count") is not None]
        if cols:
            fut = sum(self._stat(c, "future_date_count", 0) for c in cols)
            r["timeliness_late_ingestion"] = self._rule(
                "timeliness", 2, 100 if fut == 0 else max(0, 100 - fut / max(self.total_rows, 1) * 1000),
                fut == 0, f"{fut} event timestamps after ingestion time (clock skew)",
                kind="value", evidence="value", columns=cols)
        else:
            r["timeliness_late_ingestion"] = self._na("timeliness", 2, "No event-time column", kind="value")
        return r

    def check_integrity(self):
        fks = self._foreign_keys(self._primary_id())
        if not fks:
            return {"integrity_referential": self._na("integrity", 7, "No foreign-key columns",
                                                      kind="distribution")}
        high = [c for c in fks if self._stat(c, "null_percentage", 0) > 20]
        s = self._non_null(fks)
        return {"integrity_referential": self._rule(
            "integrity", 7, s, not high,
            f"Foreign keys {s:.1f}% populated" + (f"; >20% null: {', '.join(high[:3])}" if high else ""),
            kind="distribution", evidence="value", columns=fks)}

    def check_security(self):
        r = {}
        raw, ev = self._raw_pan_columns()
        r["security_pan_storage"] = self._rule(
            "security", 5, 0 if raw else 100, not raw,
            f"Unmasked PAN in: {', '.join(raw[:3])}" if raw else "No unmasked PAN (name + Luhn check)",
            kind="prohibition", evidence=ev, columns=raw)
        cvv = self.by_name("cvv")
        r["security_cvv_storage"] = self._rule(
            "security", 5, 0 if cvv else 100, not cvv,
            f"CVV-class column stored: {', '.join(cvv)}" if cvv else "No CVV storage",
            kind="prohibition", evidence="name", columns=cvv)
        cred = self.by_name("credential")
        r["security_metadata_only"] = self._rule(
            "security", 2, 0 if cred else 100, not cred,
            f"Credential/secret columns in analytic scope: {', '.join(cred)}" if cred
            else "No credential material in analytic scope", kind="prohibition", columns=cred)
        r["security_free_text_pii"] = self._free_text_pii_rule("security", 3)
        return r

    # ------------------------------------------------------------------
    # GDPR (6 rules, weight 28)
    # ------------------------------------------------------------------
    def run_gdpr(self):
        r = {}
        pii = list(dict.fromkeys(self.by_name("pii") + self.by_value("email")))
        if pii:
            purpose, ev = self.resolve("purpose", populated=True)
            r["gdpr_purpose_limitation"] = self._rule(
                "privacy", 5, 100 if purpose else 0, bool(purpose),
                "PII accompanied by a populated purpose/consent attribute" if purpose
                else f"{len(pii)} PII field(s) without a declared processing purpose",
                evidence=ev if purpose else "name", columns=purpose or pii)
            sparse = [c for c in pii if self._stat(c, "null_percentage", 0) > 80]
            s = max(0, 100 - len(sparse) * 20)
            r["gdpr_data_minimization"] = self._rule("privacy", 5, s, s > 80,
                                                     f"{len(sparse)} collected-but-unused PII field(s)",
                                                     kind="distribution", evidence="value",
                                                     columns=sparse or pii)
            basis, ev = self.resolve("consent", populated=True)
            r["gdpr_lawful_basis"] = self._rule(
                "governance", 5, 100 if basis else 0, bool(basis),
                "Lawful-basis reference populated" if basis else "PII present without lawful-basis reference",
                evidence=ev, columns=basis)
        else:
            for k, d, w in (("gdpr_purpose_limitation", "privacy", 5),
                            ("gdpr_data_minimization", "privacy", 5),
                            ("gdpr_lawful_basis", "governance", 5)):
                r[k] = self._na(d, w, "No personal data detected (name or value)")
        r["gdpr_storage_limitation"] = self._presence("governance", 4, "retention",
                                                      "Retention/erasure attribute present")
        r["gdpr_access_restriction"] = self._presence("security", 4, "access_log",
                                                      "Processing/access log present", fail_score=20)
        cred = self.by_name("credential")
        special = self.by_name("special_category")
        bad = cred + [c for c in special if c not in cred]
        r["gdpr_metadata_analytics"] = self._rule(
            "security", 5, 0 if bad else 100, not bad,
            f"Credentials or special-category data in scope: {', '.join(bad[:3])}" if bad
            else "No credentials or Art. 9 special-category data in scope",
            kind="prohibition", columns=bad)
        r["gdpr_free_text_pii"] = self._free_text_pii_rule("privacy", 4, ("ssn", "iban", "email"))
        return r

    # ------------------------------------------------------------------
    # Visa CEDP (6 rules, weight 26)
    # ------------------------------------------------------------------
    def run_visa_cedp(self):
        r = {}
        card_named = set(self.by_name("card_any"))
        unlabelled = [c for c in self.by_value("pan") + self.by_value("track") if c not in card_named]
        r["visa_data_classification"] = self._rule(
            "security", 5, 0 if unlabelled else 100, not unlabelled,
            f"Card data in unlabelled column(s): {', '.join(unlabelled[:3])}" if unlabelled
            else "All detected card data is in correctly labelled columns",
            kind="value", evidence="value", columns=unlabelled or list(card_named))

        subs, cols = [], []
        for c in self.resolve("currency")[0]:
            v = self._stat(c, "iso4217_valid_percentage")
            if v is not None:
                subs.append(v)
                cols.append(c)
        for c in self.resolve("amount")[0]:
            subs.append(100.0 if self._stat(c, "is_numeric") else 0.0)
            cols.append(c)
        for c in self._event_time_columns():
            imp = self._stat(c, "impossible_date_count", 0)
            subs.append(100 * (1 - imp / max(self.total_rows, 1)))
            cols.append(c)
        if subs:
            s = sum(subs) / len(subs)
            r["visa_secure_handling"] = self._rule("validity", 4, s, s > 95,
                                                   f"Transaction attributes {s:.1f}% format-conformant",
                                                   kind="value", evidence="value", columns=cols)
        else:
            r["visa_secure_handling"] = self._na("validity", 4, "No transaction attributes to check",
                                                 kind="value")

        raw, ev = self._raw_pan_columns()
        r["visa_no_unauthorized_storage"] = self._rule(
            "security", 5, 0 if raw else 100, not raw,
            f"Raw PAN stored in: {', '.join(raw[:3])}" if raw else "No raw PAN outside permitted systems",
            kind="prohibition", evidence=ev, columns=raw)

        found, cols = [], []
        for concept in ("amount", "currency", "temporal"):
            cs, _ = self.resolve(concept)
            found.append(bool(cs))
            cols += cs
        s = sum(found) / 3 * 100
        r["visa_transaction_completeness"] = self._rule("completeness", 5, s, s == 100,
                                                        f"{sum(found)}/3 of amount, currency, date present",
                                                        evidence="name+value", columns=cols)
        r["visa_fraud_readiness"] = self._presence("governance", 3, "fraud",
                                                   "Fraud-monitoring attributes available", fail_score=50)
        r["visa_cross_system_consistency"] = self._presence("consistency", 4, "trace",
                                                            "Cross-system trace identifier present")
        return r

    # ------------------------------------------------------------------
    # AML / FATF (6 rules, weight 27)
    # ------------------------------------------------------------------
    def run_aml_fatf(self):
        r = {}
        r["aml_kyc_identifier"] = self._presence("completeness", 5, "kyc_strict",
                                                 "Dedicated customer identity reference exists")
        addr = self.by_name("address", populated=True)
        r["aml_address_completeness"] = self._rule(
            "completeness", 5, 100 if len(addr) >= 2 else 50 * len(addr), len(addr) >= 2,
            f"{len(addr)} populated jurisdictional address field(s) (need 2)", columns=addr)
        r["aml_source_of_funds"] = self._presence("completeness", 5, "source_of_funds",
                                                  "Origin of funds attribute populated")
        r["aml_traceability"] = self._presence("integrity", 5, "account_link",
                                               "Transactions link to customer/account entity")
        amt, _ = self.resolve("amount")
        dt, _ = self.resolve("temporal")
        ok = bool(amt) and bool(dt)
        r["aml_suspicious_patterns"] = self._rule(
            "governance", 4, 100 if ok else 0, ok,
            "Volume (amount) and velocity (time) both available" if ok
            else "Cannot support volume/velocity monitoring", evidence="name+value", columns=amt + dt)
        r["aml_audit_trail"] = self._presence("governance", 3, "audit", "Transaction history is traceable")
        r["aml_benford_anomaly"] = self._benford_rule("accuracy", 3)
        r["aml_lei_validity"] = self._lei_rule("integrity", 4)
        return r

    # ------------------------------------------------------------------
    # PCI DSS (6 rules, weight 25)
    # ------------------------------------------------------------------
    def run_pci_dss(self):
        r = {}
        cvv = self.by_name("cvv")
        r["pci_no_cvv"] = self._rule("security", 5, 0 if cvv else 100, not cvv,
                                     f"CVV must never be stored: {', '.join(cvv)}" if cvv
                                     else "No card verification value stored",
                                     kind="prohibition", columns=cvv)
        raw, ev = self._raw_pan_columns()
        r["pci_pan_masking"] = self._rule("security", 5, 0 if raw else 100, not raw,
                                          f"PAN readable (Luhn-valid) in: {', '.join(raw[:3])}" if raw
                                          else "PAN absent or masked/tokenised (value-verified)",
                                          kind="prohibition", evidence=ev, columns=raw)
        r["pci_restricted_access"] = self._presence("security", 3, "security_ctrl",
                                                    "Card-data access controls inferred", fail_score=50)
        r["pci_secure_transmission"] = self._na("security", 3,
                                                "Transport security is not observable in a data profile")
        r["pci_data_lifecycle"] = self._presence("governance", 4, "retention",
                                                 "Lifecycle/deletion attributes found", fail_score=25)
        track = list(dict.fromkeys(self.by_name("track") + self.by_value("track")))
        r["pci_metadata_processing"] = self._rule(
            "security", 5, 0 if track else 100, not track,
            f"Magnetic-stripe/track data stored: {', '.join(track)}" if track else "No raw track data",
            kind="prohibition", evidence="name+value" if self.by_value("track") else "name", columns=track)
        ft = self._free_text_columns()
        if ft:
            leak = [c for c in ft if self._stat(c, "freetext_card_percentage", 0) > 0]
            r["pci_pan_in_free_text"] = self._rule(
                "security", 5, 0 if leak else 100, not leak,
                f"Luhn-valid card numbers inside free text: {', '.join(leak[:3])}" if leak
                else "No card numbers hidden in free-text fields", kind="prohibition", evidence="value",
                columns=leak or ft)
        else:
            r["pci_pan_in_free_text"] = self._na("security", 5, "No free-text column", kind="prohibition")
        return r

    # ------------------------------------------------------------------
    # Basel II / III (6 rules, weight 26)
    # ------------------------------------------------------------------
    def run_basel(self):
        r = {}
        exp = [c for c in self.columns if matches(c, {"amount", "balance", "exposure", "principal",
                                                       "limit", "debit", "amt"})]
        exp += [c for c in self.by_value("amount") if c not in exp]
        r["basel_amount_accuracy"] = self._negative_amount_rule("accuracy", 5, exp)
        r["basel_arithmetic_consistency"] = self._arithmetic_rule("accuracy", 4)
        pk = self._primary_id()
        fks = self._foreign_keys(pk)
        if fks:
            s = self._non_null(fks)
            r["basel_referential_integrity"] = self._rule("integrity", 5, s, s > 90,
                                                          f"Referenced entities {s:.1f}% populated",
                                                          kind="distribution", evidence="value", columns=fks)
        else:
            r["basel_referential_integrity"] = self._na("integrity", 5, "No entity references",
                                                        kind="distribution")
        if pk and self.total_rows:
            uniq = self._stat(pk, "unique_count", 0) >= self.total_rows
            dup = self.checks.get("duplicate_row_count", 0)
            ok = uniq and not dup
            r["basel_duplicate_prevention"] = self._rule(
                "uniqueness", 5, 100 if ok else 50, ok,
                f"'{pk}' unique={uniq}, duplicate rows={dup}", kind="distribution",
                evidence="value", columns=[pk])
        else:
            r["basel_duplicate_prevention"] = self._na("uniqueness", 5, "No exposure identifier",
                                                       kind="distribution")
        r["basel_cross_ledger"] = self._presence("consistency", 3, "ledger",
                                                 "Ledger alignment attributes", fail_score=50)
        r["basel_timeliness"] = self._age_rule("timeliness", 4, "Risk-data timeliness")
        r["basel_counterparty_lei"] = self._lei_rule("integrity", 4)
        return r
