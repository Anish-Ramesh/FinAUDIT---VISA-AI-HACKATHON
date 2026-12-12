"""
Weighted scoring — Phase 2.

Phase 1 aggregated the binary ``passed`` flag over *all* rules, which (a)
discarded the continuous score each rule already computes and (b) let rules
that can never fail inflate every score (the measured score floor).

Phase 2 reports:
  * ``overall_score``  — graded: sum(w * score/100) / sum(w) over assessable rules
  * ``binary_score``   — Phase 1 semantics, but over assessable rules only
  * ``legacy_score``   — exact Phase 1 formula (non-assessable counted as pass),
                         kept so results can be compared across versions
  * ``coverage``       — share of the standard's weight that was assessable
Dimensions come from each rule's explicit ``dimension`` field.
"""


def _dim(key: str, res: dict) -> str:
    return res.get("dimension") or key.split("_")[0]


def calculate_scores(rule_results: dict) -> dict:
    dims = {}
    tot_w = ass_w = graded = passed_w = legacy_pass = 0.0
    counts = {"passed": 0, "failed": 0, "not_assessable": 0}

    for key, res in rule_results.items():
        w = float(res.get("weight", 0))
        tot_w += w
        d = dims.setdefault(_dim(key, res), {"w": 0.0, "g": 0.0, "p": 0.0, "rules": 0, "na": 0})
        d["rules"] += 1
        assessable = res.get("assessable", True)
        if not assessable:
            counts["not_assessable"] += 1
            legacy_pass += w
            d["na"] += 1
            continue
        ass_w += w
        d["w"] += w
        sc = float(res.get("score") or 0)
        graded += w * sc / 100
        d["g"] += w * sc / 100
        if res.get("passed"):
            passed_w += w
            legacy_pass += w
            d["p"] += w
            counts["passed"] += 1
        else:
            counts["failed"] += 1

    def pct(a, b):
        return round(a / b * 100, 2) if b else None

    dimension_scores = {k: pct(v["g"], v["w"]) for k, v in dims.items() if v["w"]}
    overall = pct(graded, ass_w)
    blockers = [k for k, r in rule_results.items()
                if r.get("assessable", True) and not r.get("passed") and r.get("severity") == "blocker"]
    sev = {}
    for r in rule_results.values():
        if r.get("assessable", True) and not r.get("passed"):
            sev[r.get("severity", "major")] = sev.get(r.get("severity", "major"), 0) + 1
    return {
        "overall_score": overall if overall is not None else 0.0,
        "health_score": overall if overall is not None else 0.0,
        "binary_score": pct(passed_w, ass_w) or 0.0,
        "legacy_score": pct(legacy_pass, tot_w) or 0.0,
        "coverage": pct(ass_w, tot_w) or 0.0,
        "assessable_weight": ass_w,
        "total_weight": tot_w,
        "rule_counts": counts,
        "dimension_scores": dimension_scores,
        "dimension_binary_scores": {k: pct(v["p"], v["w"]) for k, v in dims.items() if v["w"]},
        "dimension_details": {k: {"weight": v["w"], "rules": v["rules"], "not_assessable": v["na"]}
                              for k, v in dims.items()},
        "blockers": blockers,
        "failed_by_severity": sev,
        "scoring_model": "graded-assessable-v2.1",
        "rule_results": rule_results,
    }


def opinion_for(score: float, blockers: list | None = None) -> str:
    """Single source of truth for the audit opinion (used by API, chat, CLI and PDF).

    A failed blocker (a prohibition such as stored CVV or raw PAN) forces an
    Adverse opinion whatever the numeric score: partial credit never offsets it.
    """
    if score is None:
        return "Disclaimer"
    if blockers:
        return "Adverse"
    if score >= 90:
        return "Unqualified"
    if score >= 70:
        return "Qualified"
    return "Adverse"
