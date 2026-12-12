"""
Phase 1 vs Phase 2 benchmark. Every number in the Phase 2 paper section and
report chapter is produced by this script.

    cd backend && python -m benchmarks.run_benchmark [--quick]

Outputs benchmarks/results/phase2_results.json and a markdown summary.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from benchmarks.datasets import CORPUS, PLANTED, PLANTED_STANDARD  # noqa: E402
from benchmarks.fuzz import fuzz  # noqa: E402
from benchmarks.legacy_v1.ingestion import profile_dataset as profile_v1  # noqa: E402
from benchmarks.legacy_v1.rules_engine import RulesEngine as EngineV1  # noqa: E402
from benchmarks.legacy_v1.scoring import calculate_scores as score_v1  # noqa: E402
from core.rules_engine import STANDARDS, RulesEngine as EngineV2  # noqa: E402
from core.vocab import matches_concept, is_event_time  # noqa: E402
from services.ingestion import profile_dataset as profile_v2  # noqa: E402
from services.ingestion import profile_dataset_pandas as profile_pandas  # noqa: E402
from services.connectors import profile_source  # noqa: E402
from services.scoring import calculate_scores as score_v2  # noqa: E402

V1_STD = {"General Transaction": "General Transaction", "GDPR": "GDPR", "Visa CEDP": "Visa CEDP",
          "AML / FATF": "AML / FATF", "PCI DSS": "PCI DSS", "Basel II / III": "Basel II / III"}


def run_matrix(sizes):
    profiles, matrix, rules_by = {}, {}, {}
    for name, fn in CORPUS.items():
        key = name[:2]
        df = fn(n=sizes[key]) if key in sizes else fn()
        m1, m2 = profile_v1(df), profile_v2(df)
        profiles[name] = (m1, m2, len(df), len(df.columns))
        matrix[name] = {}
        rules_by[name] = {}
        for std in STANDARDS:
            r1 = EngineV1(m1).run_compliance(V1_STD[std])
            r2 = EngineV2(m2).run_compliance(std)
            s1, s2 = score_v1(r1), score_v2(r2)
            matrix[name][std] = {"v1": s1["overall_score"], "v2": s2["overall_score"],
                                 "v2_binary": s2["binary_score"], "v2_coverage": s2["coverage"]}
            rules_by[name][std] = (r1, r2)
        print(f"  {name}: {len(df):,} x {len(df.columns)}  "
              + "  ".join(f"{s[:5]} {matrix[name][s]['v1']:.1f}->{matrix[name][s]['v2']:.1f}" for s in STANDARDS))
    return profiles, matrix, rules_by


def detection(rules_by):
    out = {}
    for pid, (desc, keys) in PLANTED.items():
        std = PLANTED_STANDARD.get(pid, "General Transaction")
        g1 = rules_by["D1 governed"][std]
        g2 = rules_by["D2 defective"][std]
        res = {"standard": std}
        for ver, idx in (("v1", 0), ("v2", 1)):
            present = [k for k in keys if k in g2[idx]]
            fired = [k for k in present if g2[idx][k].get("passed") is False
                     and g1[idx].get(k, {}).get("passed") is not False]
            if not present:
                res[ver] = "no rule"
            else:
                res[ver] = "detected" if len(fired) == len(keys) else ("partial" if fired else "missed")
            res[ver + "_rules"] = fired
        res["v2_detail"] = "; ".join(g2[1][k]["details"] for k in keys if k in g2[1])
        res["v1_d1_false_positive"] = [k for k in keys if g1[0].get(k, {}).get("passed") is False]
        out[pid] = {"defect": desc, **res}
    return out


COLLISION_NAMES = {
    # name: concepts it genuinely belongs to (anything else is a collision)
    "updated_by": set(), "modified_by": set(), "validated_by": set(), "national_id": {"identifier"},
    "designation": set(), "mandate_id": {"identifier"}, "candidate_ref": {"identifier"},
    "nationality": {"country"}, "ip_address": set(), "update_count": set(), "timezone_offset": set(),
    "description": set(), "accountability_flag": set(), "keystone_flag": set(),
    "position_title": set(), "settlement_date": {"date"},
}
V1_PATTERNS = {"date": r"date|time", "country": r"country|cntry|nation",
               "identifier": r"id|uuid|key", "address": r"address|city|state|zip|postal|country|nation"}


def collisions():
    rows, n1, n2 = [], 0, 0
    for name, truth in COLLISION_NAMES.items():
        hit1 = {c for c, p in V1_PATTERNS.items() if re.search(p, name, re.I)}
        hit2 = set()
        if is_event_time(name):
            hit2.add("date")
        for c in ("country", "identifier", "address"):
            if matches_concept(name, c):
                hit2.add(c)
        bad1, bad2 = hit1 - truth, hit2 - truth
        n1 += bool(bad1)
        n2 += bool(bad2)
        rows.append({"name": name, "v1_false_hits": sorted(bad1), "v2_false_hits": sorted(bad2)})
    return {"names": len(COLLISION_NAMES), "v1_colliding": n1, "v2_colliding": n2, "rows": rows}


def scaling(sizes):
    from benchmarks.datasets import governed
    out = []
    for n in sizes:
        df = governed(n, seed=9)
        mem = df.memory_usage(deep=True).sum()
        t = time.perf_counter(); m1 = profile_v1(df); p1 = time.perf_counter() - t
        t = time.perf_counter(); m2 = profile_v2(df); p2 = time.perf_counter() - t
        t = time.perf_counter(); profile_pandas(df); pp = time.perf_counter() - t
        pq = HERE / "results" / f"_scale_{n}.parquet"
        pq.parent.mkdir(exist_ok=True)
        df.to_parquet(pq)
        t = time.perf_counter(); profile_source(str(pq)); pf = time.perf_counter() - t
        # memory in a separate, untimed pass: tracemalloc slows allocation-heavy code several-fold
        import tracemalloc
        tracemalloc.start()
        profile_source(str(pq))
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        pq.unlink()
        t = time.perf_counter()
        for _ in range(50):
            score_v2(EngineV2(m2).run_compliance("General Transaction"))
        e2 = (time.perf_counter() - t) / 50 * 1000
        t = time.perf_counter()
        for _ in range(50):
            score_v1(EngineV1(m1).run_compliance("General Transaction"))
        e1 = (time.perf_counter() - t) / 50 * 1000
        size2 = len(json.dumps(m2).encode())
        out.append({"rows": n, "profile_v1_s": round(p1, 3), "profile_v2_s": round(p2, 3),
                    "profile_v2_pandas_s": round(pp, 3), "profile_v2_file_s": round(pf, 3),
                    "file_python_peak_mb": round(peak / 2**20, 1),
                    "engine_v1_ms": round(e1, 3), "engine_v2_ms": round(e2, 3),
                    "projection_v1_bytes": len(json.dumps(m1).encode()), "projection_v2_bytes": size2,
                    "dataframe_bytes": int(mem), "reduction_v2": round(mem / size2)})
        print(f"  {n:>9,} rows  profile v1 {p1:.3f}s v2-duckdb {p2:.3f}s v2-pandas {pp:.3f}s v2-file {pf:.3f}s "
              f"(py peak {peak / 2**20:.0f} MB)  engine v1 {e1:.3f}ms v2 {e2:.3f}ms  |pi| {size2:,}B")
    return out


def determinism(m2, runs=200):
    digests = set()
    for _ in range(runs):
        s = score_v2(EngineV2(m2).run_compliance("General Transaction"))
        digests.add(json.dumps(s, sort_keys=True))
    return len(digests)


def rescale_only():
    """Re-measure only the scaling table and patch it into the existing results file."""
    path = HERE / "results" / "phase2_results.json"
    out = json.loads(path.read_text())
    out["scaling"] = scaling([1_000, 10_000, 100_000, 500_000, 1_000_000])
    path.write_text(json.dumps(out, indent=1, default=str))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--scaling-only", action="store_true")
    args = ap.parse_args()
    if args.scaling_only:
        return rescale_only()
    sizes = {"D1": 5000, "D2": 5000, "D3": 2000, "D4": 5000, "D5": 2000} if args.quick else {}
    print("Score matrix (Phase 1 -> Phase 2 graded):")
    profiles, matrix, rules_by = run_matrix(sizes)
    det = detection(rules_by)
    print("Planted defects:", {k: (v["v1"], v["v2"]) for k, v in det.items()})
    col = collisions()
    print(f"Collisions: v1 {col['v1_colliding']}/{col['names']}  v2 {col['v2_colliding']}/{col['names']}")
    nprof = 3000 if args.quick else 30000
    print(f"Fuzzing {nprof:,} profiles x 6 standards ...")
    f1 = fuzz(EngineV1, score_v1, STANDARDS, profiles=nprof)
    f2 = fuzz(EngineV2, score_v2, STANDARDS, profiles=nprof)
    print("  v1 crashes:", f1["crashes"], " v2 crashes:", f2["crashes"])
    for s in STANDARDS:
        print(f"  {s:20} v1 uncond {len(f1['standards'][s]['unconditional'])} floor {f1['standards'][s]['floor_pct']}%"
              f" | v2 uncond {len(f2['standards'][s]['unconditional'])} floor {f2['standards'][s]['floor_pct']}%"
              f" never-assessable {f2['standards'][s]['never_assessable']}")
    print("Scaling:")
    scale = scaling([1_000, 10_000, 100_000] if args.quick else [1_000, 10_000, 100_000, 500_000, 1_000_000])
    det_runs = determinism(profiles["D1 governed"][1])
    parity = {}
    for name, fn in CORPUS.items():
        df = fn(5000)
        a, b = profile_pandas(df), profile_v2(df)
        parity[name] = sum(1 for s in STANDARDS for k, r in EngineV2(a).run_compliance(s).items()
                           if r["passed"] != EngineV2(b).run_compliance(s)[k]["passed"])
    print("Engine parity (verdict differences pandas vs DuckDB):", parity)
    rename = {}
    for std in STANDARDS:
        rename[std] = {"v1_drop": round(matrix["D1 governed"][std]["v1"] - matrix["D4 opaque"][std]["v1"], 1),
                       "v2_drop": round(matrix["D1 governed"][std]["v2"] - matrix["D4 opaque"][std]["v2"], 1)}
    out = {"matrix": matrix, "detection": det, "collisions": col,
           "fuzz_v1": {k: v for k, v in f1.items()}, "fuzz_v2": f2, "scaling": scale,
           "determinism_distinct_reports": det_runs, "rename_sensitivity": rename, "engine_parity": parity,
           "rule_count": sum(len(EngineV2({"total_rows": 0, "columns": {}}).run_compliance(s)) for s in STANDARDS),
           "corpus": {k: {"rows": v[2], "cols": v[3]} for k, v in profiles.items()}}
    res_dir = HERE / "results"
    res_dir.mkdir(exist_ok=True)
    (res_dir / ("phase2_results_quick.json" if args.quick else "phase2_results.json")).write_text(
        json.dumps(out, indent=1, default=str))
    print("Determinism: distinct reports over 200 runs =", det_runs)
    print("Rename sensitivity:", rename)


if __name__ == "__main__":
    main()
