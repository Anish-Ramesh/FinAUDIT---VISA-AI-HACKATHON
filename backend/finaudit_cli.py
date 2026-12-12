"""
FinAUDIT command-line compliance gate.

    finaudit audit data.parquet --standard pci --fail-under 85
    finaudit audit s3://bucket/exports/*.parquet --standard all --json report.json --sql-fix fix.sql
    finaudit audit postgresql://user@host/db --table public.payments --standard basel --strict-pushdown
    finaudit audit snowflake://... --table SCHEMA.PAYMENTS --standard general
    finaudit verify report.json
    finaudit rules --standard aml

Exit codes: 0 = passed, 1 = below threshold or a blocker failed, 2 = usage/connection error.
Only metadata leaves the source; no model is called unless --explain is given.
"""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ALIASES = {"general": "General Transaction", "gdpr": "GDPR", "visa": "Visa CEDP", "cedp": "Visa CEDP",
           "aml": "AML / FATF", "fatf": "AML / FATF", "pci": "PCI DSS", "basel": "Basel II / III"}


def _standards(arg: str) -> list:
    from core.rules_engine import STANDARDS
    if arg.lower() == "all":
        return STANDARDS
    out = []
    for part in arg.split(","):
        std = ALIASES.get(part.strip().lower())
        if not std:
            raise SystemExit(f"unknown standard {part!r}; use one of {', '.join(ALIASES)} or all")
        out.append(std)
    return out


def _bar(score: float, width: int = 20) -> str:
    filled = int(round((score or 0) / 100 * width))
    return "#" * filled + "." * (width - filled)


def cmd_audit(a) -> int:
    from core.rules_engine import RulesEngine
    from services.connectors import profile_source
    from services.remediation import build_artifacts
    from services.scoring import calculate_scores, opinion_for

    ref = None
    if a.reference:
        from services.reference import reference_for_profiling
        ref = reference_for_profiling(True)
    try:
        meta = profile_source(a.source, table=a.table, privacy_mode=a.privacy, strict_pushdown=a.strict_pushdown,
                              reference=ref)
    except Exception as e:  # noqa: BLE001 - surface connection/format problems as exit 2
        print(f"finaudit: cannot profile {a.source}: {e}", file=sys.stderr)
        return 2
    results, failed = {}, False
    eng = RulesEngine(meta)
    for std in _standards(a.standard):
        sc = calculate_scores(eng.run_compliance(std))
        op = opinion_for(sc["health_score"], sc["blockers"])
        below = sc["health_score"] < a.fail_under
        blocked = bool(sc["blockers"]) and not a.allow_blockers
        failed |= below or blocked
        results[std] = {"scores": sc, "opinion": op, "passed_gate": not (below or blocked)}
    if not a.quiet:
        print(f"\nFinAUDIT  {a.source}  ({meta['total_rows']:,} rows x {meta['total_columns']} cols, "
              f"engine={meta.get('engine')}, detectors={meta.get('detector_mode')})\n")
        for std, r in results.items():
            sc = r["scores"]
            mark = "PASS" if r["passed_gate"] else "FAIL"
            print(f"  {mark}  {std:<20} {sc['health_score']:6.1f}  [{_bar(sc['health_score'])}]  "
                  f"coverage {sc['coverage']:5.1f}%  {r['opinion']}")
            for b in sc["blockers"]:
                print(f"        BLOCKER  {b}: {sc['rule_results'][b]['details']}")
            if a.verbose:
                for k, rr in sc["rule_results"].items():
                    if rr.get("assessable", True) and not rr["passed"]:
                        print(f"        fail  {k:<34} {rr['details']}")
        print(f"\n  gate: fail-under {a.fail_under}{'' if a.allow_blockers else ' + no blockers'} -> "
              f"{'FAILED' if failed else 'passed'}\n")
    std0 = next(iter(results))
    eng_map = eng.column_map()
    if a.sql_fix or a.expectations or a.dbt:
        art = build_artifacts(results[std0]["scores"]["rule_results"], eng_map, meta, std0, table=a.table_name)
        for path, key in ((a.sql_fix, "sql"), (a.expectations, "great_expectations"), (a.dbt, "dbt")):
            if path:
                Path(path).write_text(art[key], encoding="utf-8")
    if a.json:
        out = {"source": a.source, "metadata": meta, "results": results, "gate": {"failed": failed,
                                                                                    "fail_under": a.fail_under}}
        if a.sign:
            from services.provenance import provenance_service
            out["provenance"] = provenance_service.sign_record({
                "source": a.source, "metadata_hash": provenance_service.compute_fingerprint(meta),
                "scores": {s: r["scores"]["health_score"] for s, r in results.items()},
                "rules_hash": provenance_service.compute_fingerprint(
                    {s: r["scores"]["rule_results"] for s, r in results.items()})})
        if a.explain:
            from ai.agent import run_advisory_agent
            analysis, _ = asyncio.run(run_advisory_agent(results[std0]["scores"], meta, std0, eng_map))
            out["analysis"] = analysis
        Path(a.json).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return 1 if failed else 0


def cmd_verify(a) -> int:
    from services.provenance import provenance_service
    obj = json.loads(Path(a.report).read_text(encoding="utf-8"))
    res = provenance_service.verify(obj["provenance"], obj if "scores" in obj else None)
    for c in res["checks"]:
        print(("ok  " if c["ok"] else ("--  " if c.get("informational") else "BAD ")) + c["detail"])
    print("VALID" if res["valid"] else "INVALID")
    return 0 if res["valid"] else 1


def cmd_rules(a) -> int:
    from core.rules_engine import RulesEngine
    eng = RulesEngine({"total_rows": 0, "columns": {}})
    for std in _standards(a.standard):
        print(f"\n{std}")
        for k, r in eng.run_compliance(std).items():
            print(f"  {k:<34} {r['dimension']:<13} w={r['weight']}  {r['kind']:<12} {r['severity']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="finaudit", description="Metadata-only financial data compliance gate")
    sub = p.add_subparsers(dest="cmd", required=True)
    au = sub.add_parser("audit", help="profile a source and score it")
    au.add_argument("source", help="file/glob, s3://, gs://, https://, postgresql://, mysql://, sqlite:///, or a SQLAlchemy URL")
    au.add_argument("--table", help="table for database sources (schema.table)")
    au.add_argument("--standard", default="general", help="general|gdpr|visa|aml|pci|basel|all (comma-separated)")
    au.add_argument("--fail-under", type=float, default=float(os.environ.get("FINAUDIT_FAIL_UNDER", 0)))
    au.add_argument("--allow-blockers", action="store_true", help="do not fail the gate on blocker findings")
    au.add_argument("--strict-pushdown", action="store_true", help="aggregates only; no value sample leaves the source")
    au.add_argument("--privacy", choices=["standard", "strict"], default="standard")
    au.add_argument("--reference", action="store_true", help="use Apizie live currency reference data")
    au.add_argument("--json", help="write the full result (metadata + verdicts) to this file")
    au.add_argument("--sign", action="store_true", help="RSA-PSS sign the JSON result")
    au.add_argument("--explain", action="store_true", help="add the AI remediation narrative (needs GOOGLE_API_KEY)")
    au.add_argument("--sql-fix", help="write a DuckDB remediation script")
    au.add_argument("--expectations", help="write a Great Expectations suite (JSON)")
    au.add_argument("--dbt", help="write a dbt schema.yml with tests")
    au.add_argument("--table-name", default="dataset", help="table name used in generated SQL/dbt")
    au.add_argument("-v", "--verbose", action="store_true")
    au.add_argument("-q", "--quiet", action="store_true")
    au.set_defaults(fn=cmd_audit)
    ve = sub.add_parser("verify", help="verify a signed FinAUDIT report JSON")
    ve.add_argument("report")
    ve.set_defaults(fn=cmd_verify)
    ru = sub.add_parser("rules", help="list the rule catalogue")
    ru.add_argument("--standard", default="all")
    ru.set_defaults(fn=cmd_rules)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
