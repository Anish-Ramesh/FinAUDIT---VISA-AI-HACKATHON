"""
Executable remediation artifacts generated from the verdict set.

Inputs are the failing rules, the column map and the profile — column names
and statistics only, never values. Outputs:

* ``sql``   DuckDB-dialect fix script (masking, dropping prohibited columns,
            normalising formats, de-duplication) plus diagnostic queries
* ``great_expectations`` an expectation suite that locks the fixes in
* ``dbt``   a schema.yml with tests for the same columns

The SQL is meant to be run on a copy first; destructive statements are
grouped under a clear header.
"""
import json
from datetime import datetime, timezone

import yaml

from core.vocab import ISO_3166_ALPHA2, ISO_4217


def q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _fails(rules: dict) -> dict:
    return {k: r for k, r in rules.items() if r.get("assessable", True) and not r.get("passed")}


def _cols_with(column_map: dict, concept: str) -> list:
    return [c for c, m in (column_map or {}).items() if concept in (m.get("concepts") or {})]


def _flagged(column_map: dict, flag: str) -> list:
    return [c for c, m in (column_map or {}).items() if flag in (m.get("flags") or [])]


def build_sql(rules: dict, column_map: dict, metadata: dict, table: str = "dataset") -> str:
    f = _fails(rules)
    cols = metadata.get("columns", {})
    t = q(table)
    destructive, normalise, diagnostics = [], [], []

    drop = sorted(set(_flagged(column_map, "cvv") + _flagged(column_map, "track_data")))
    if drop and ({"security_cvv_storage", "pci_no_cvv", "pci_metadata_processing"} & set(f)):
        destructive.append("-- PCI DSS 3.3.1: sensitive authentication data must not be retained after authorization")
        destructive += [f"ALTER TABLE {t} DROP COLUMN {q(c)};" for c in drop]

    raw = _flagged(column_map, "raw_pan")
    if raw and ({"security_pan_storage", "pci_pan_masking", "visa_no_unauthorized_storage"} & set(f)):
        destructive.append("-- PCI DSS 3.5.1: render PAN unreadable (truncate to first 6 / last 4)")
        for c in raw:
            if cols.get(c, {}).get("is_numeric"):
                destructive.append(f"ALTER TABLE {t} ALTER {q(c)} TYPE VARCHAR;")
            v = f"CAST({q(c)} AS VARCHAR)"
            destructive.append(f"UPDATE {t} SET {q(c)} = left({v}, 6) || repeat('*', greatest(length({v}) - 10, 0)) "
                               f"|| right({v}, 4) WHERE {q(c)} IS NOT NULL;")

    ft = _flagged(column_map, "pii_in_text")
    if ft and ({"security_free_text_pii", "gdpr_free_text_pii", "pci_pan_in_free_text"} & set(f)):
        destructive.append("-- GDPR Art. 5(1)(c) / PCI DSS 3.5.1: redact identifiers hidden in free text")
        for c in ft:
            v = f"CAST({q(c)} AS VARCHAR)"
            destructive.append(
                f"UPDATE {t} SET {q(c)} = regexp_replace(regexp_replace(regexp_replace(regexp_replace({v}, "
                f"'\\b\\d{{3}}-\\d{{2}}-\\d{{4}}\\b', '[SSN]', 'g'), "
                f"'[^@\\s]+@[^@\\s]+\\.[A-Za-z]{{2,}}', '[EMAIL]', 'g'), "
                f"'\\b[A-Z]{{2}}\\d{{2}}[A-Z0-9]{{11,30}}\\b', '[IBAN]', 'g'), "
                f"'(\\d[ -]?){{12,18}}\\d', '[CARD]', 'g') WHERE {q(c)} IS NOT NULL;")

    if "uniqueness_composite_key" in f:
        destructive.append("-- Remove fully duplicated rows")
        destructive.append(f"CREATE OR REPLACE TABLE {t} AS SELECT DISTINCT * FROM {t};")

    if "validity_date_format" in f:
        for c in rules["validity_date_format"].get("columns", []):
            if cols.get(c, {}).get("non_iso_date_percentage", 0) > 0:
                v = f"CAST({q(c)} AS VARCHAR)"
                normalise.append(f"-- ISO 8601: convert day-first dates in {c}")
                normalise.append(
                    f"UPDATE {t} SET {q(c)} = strftime(try_strptime(replace(replace({v}, '.', '/'), '-', '/'), "
                    f"'%d/%m/%Y'), '%Y-%m-%d') WHERE regexp_full_match({v}, '\\d{{1,2}}[/.-]\\d{{1,2}}[/.-]\\d{{4}}');")
    for key, label in (("validity_currency_code", "currency"), ("validity_country_code", "country")):
        if key in f:
            for c in rules[key].get("columns", []):
                normalise.append(f"-- Upper-case {label} codes in {c}; review what remains invalid")
                normalise.append(f"UPDATE {t} SET {q(c)} = upper(trim(CAST({q(c)} AS VARCHAR)));")
                ref = sorted(ISO_4217 if label == "currency" else ISO_3166_ALPHA2)
                lst = ", ".join(f"'{x}'" for x in ref)
                diagnostics.append(f"SELECT {q(c)}, count(*) FROM {t} WHERE {q(c)} NOT IN ({lst}) GROUP BY 1;")
    if "consistency_status_mismatch" in f:
        for c in rules["consistency_status_mismatch"].get("columns", []):
            normalise.append(f"-- Controlled vocabulary for {c}")
            normalise.append(f"UPDATE {t} SET {q(c)} = upper(trim(CAST({q(c)} AS VARCHAR)));")

    if "uniqueness_transaction_id" in f:
        for c in rules["uniqueness_transaction_id"].get("columns", []):
            diagnostics.append(f"-- Duplicate identifiers in {c}")
            diagnostics.append(f"SELECT {q(c)}, count(*) AS n FROM {t} GROUP BY 1 HAVING count(*) > 1 ORDER BY n DESC;")
    if "accuracy_negative_amounts" in f:
        for c in rules["accuracy_negative_amounts"].get("columns", []):
            diagnostics.append(f"SELECT count(*) AS negative_rows FROM {t} WHERE {q(c)} < 0;")
    if "accuracy_arithmetic" in f:
        diagnostics.append("-- Rows whose total does not equal the sum of its components")
        for chk in (metadata.get("dataset_checks") or {}).get("arithmetic_checks", []):
            parts = " + ".join(f"coalesce({q(c)}, 0)" for c in chk["components"])
            diagnostics.append(f"SELECT count(*) FROM {t} WHERE abs({q(chk['target'])} - ({parts})) > "
                               f"abs({q(chk['target'])}) * 0.005 + 0.01;")
    for key in ("integrity_referential", "completeness_mandatory_nulls"):
        if key in f:
            for c in rules[key].get("columns", [])[:6]:
                if cols.get(c, {}).get("null_count"):
                    diagnostics.append(f"SELECT count(*) AS missing_{_ident(c)} FROM {t} WHERE {q(c)} IS NULL;")
                    diagnostics.append(f"-- after backfilling: ALTER TABLE {t} ALTER {q(c)} SET NOT NULL;")

    adds = []
    for key, name, typ in (("gdpr_storage_limitation", "retention_expires", "DATE"),
                           ("pci_data_lifecycle", "retention_expires", "DATE"),
                           ("gdpr_lawful_basis", "lawful_basis", "VARCHAR"),
                           ("gdpr_purpose_limitation", "processing_purpose", "VARCHAR"),
                           ("completeness_audit_trail", "updated_at", "TIMESTAMP"),
                           ("completeness_source_of_funds", "source_of_funds", "VARCHAR"),
                           ("aml_source_of_funds", "source_of_funds", "VARCHAR")):
        if key in f and name not in cols and name not in [a[0] for a in adds]:
            adds.append((name, typ, key))
    schema = [f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {q(n)} {typ};  -- {k}" for n, typ, k in adds]

    head = [
        "-- FinAUDIT remediation script (DuckDB dialect)",
        f"-- Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} from rule verdicts and column names only.",
        f"-- Replace {table!r} with your table. Run on a copy and review before applying to production.",
        "",
    ]
    out = list(head)
    for title, block in (("1. Destructive fixes (prohibited data)", destructive), ("2. Normalisation", normalise),
                         ("3. Schema additions for governance attributes", schema),
                         ("4. Diagnostic queries (read-only)", diagnostics)):
        if block:
            out += [f"-- ===== {title} =====", *block, ""]
    if len(out) == len(head):
        out.append("-- No failing rule has an automatic SQL fix.")
    return "\n".join(out)


def _ident(c: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in c).strip("_").lower() or "col"


def build_expectations(rules: dict, column_map: dict, metadata: dict, standard: str) -> dict:
    cols = metadata.get("columns", {})
    exp = []

    def add(kind, **kw):
        exp.append({"expectation_type": kind, "kwargs": kw, "meta": {"source": "FinAUDIT"}})

    prohibited = set(_flagged(column_map, "cvv") + _flagged(column_map, "track_data"))
    if prohibited:
        add("expect_table_columns_to_match_set", column_set=[c for c in cols if c not in prohibited], exact_match=True)
    for c in _flagged(column_map, "raw_pan") + [c for c in _cols_with(column_map, "masked")
                                                if "pan" in (column_map[c].get("concepts") or {})]:
        add("expect_column_values_to_match_regex", column=c, regex=r"^\d{0,6}[Xx*#]{4,}\d{2,4}$")
    for k in ("uniqueness_transaction_id", "basel_duplicate_prevention"):
        for c in (rules.get(k) or {}).get("columns", [])[:1]:
            add("expect_column_values_to_be_unique", column=c)
            add("expect_column_values_to_not_be_null", column=c)
    for c in (rules.get("completeness_mandatory_nulls") or {}).get("columns", []):
        add("expect_column_values_to_not_be_null", column=c, mostly=0.95)
    for c in _cols_with(column_map, "currency"):
        add("expect_column_values_to_be_in_set", column=c, value_set=sorted(ISO_4217))
    for c in _cols_with(column_map, "country"):
        if "country" in (column_map[c].get("concepts") or {}) and cols.get(c, {}).get("iso3166_valid_percentage"):
            add("expect_column_values_to_be_in_set", column=c, value_set=sorted(ISO_3166_ALPHA2))
    for c in _cols_with(column_map, "temporal"):
        if cols.get(c, {}).get("dtype") == "object":
            add("expect_column_values_to_match_regex", column=c, regex=r"^\d{4}-\d{2}-\d{2}")
    for c in (rules.get("accuracy_negative_amounts") or {}).get("columns", []):
        add("expect_column_values_to_be_between", column=c, min_value=0)
    for c in _flagged(column_map, "pii_in_text") or _cols_with(column_map, "free_text"):
        add("expect_column_values_to_not_match_regex", column=c, regex=r"\b\d{3}-\d{2}-\d{4}\b")
    return {"expectation_suite_name": f"finaudit_{_ident(standard)}", "expectations": exp,
            "meta": {"generated_by": "FinAUDIT", "standard": standard,
                     "note": "Locks the remediated state; add to your Great Expectations checkpoint."}}


def build_dbt(rules: dict, column_map: dict, metadata: dict, model: str = "dataset") -> str:
    cols = metadata.get("columns", {})
    tests = {}

    def add(c, test):
        tests.setdefault(c, [])
        if test not in tests[c]:
            tests[c].append(test)

    for k in ("uniqueness_transaction_id", "basel_duplicate_prevention"):
        for c in (rules.get(k) or {}).get("columns", [])[:1]:
            add(c, "unique")
            add(c, "not_null")
    for c in (rules.get("completeness_mandatory_nulls") or {}).get("columns", []):
        add(c, "not_null")
    for c in _cols_with(column_map, "currency"):
        if cols.get(c, {}).get("dtype") == "object":
            add(c, {"accepted_values": {"values": sorted(ISO_4217)}})
    for c in (rules.get("accuracy_negative_amounts") or {}).get("columns", []):
        add(c, {"dbt_utils.accepted_range": {"min_value": 0}})
    model_cols = [{"name": c, "tests": t} for c, t in tests.items()]
    doc = {"version": 2, "models": [{
        "name": model,
        "description": "Data tests generated by FinAUDIT from the failing compliance rules. "
                       "accepted_range requires the dbt_utils package.",
        "columns": model_cols}]}
    prohibited = sorted(set(_flagged(column_map, "cvv") + _flagged(column_map, "track_data")))
    header = "# FinAUDIT generated dbt tests\n"
    if prohibited:
        header += "# Prohibited columns must be removed from the model entirely: " + ", ".join(prohibited) + "\n"
    return header + yaml.safe_dump(doc, sort_keys=False, width=120)


def build_artifacts(rules: dict, column_map: dict, metadata: dict, standard: str, table: str = "dataset") -> dict:
    return {
        "sql": build_sql(rules, column_map, metadata, table),
        "great_expectations": json.dumps(build_expectations(rules, column_map, metadata, standard), indent=2),
        "dbt": build_dbt(rules, column_map, metadata, table),
        "table": table,
    }
