"""
Schema drift between two metadata projections (baseline vs current).

Both inputs are projections, so drift detection never needs raw data from
either upload. This makes ``consistency_schema_drift`` assessable whenever a
baseline is supplied, instead of being an unconditional pass.
"""

NULL_SHIFT_PP = 10.0      # percentage-point change in missingness worth reporting
UNIQUE_SHIFT_RATIO = 0.5  # relative change in cardinality worth reporting


def _family(dtype: str) -> str:
    d = (dtype or "").lower()
    if "int" in d or "float" in d:
        return "numeric"
    if "datetime" in d:
        return "datetime"
    if "bool" in d:
        return "bool"
    return "text"


def compute_drift(baseline: dict, current: dict) -> dict:
    b = baseline.get("columns", {}) or {}
    c = current.get("columns", {}) or {}
    removed = [k for k in b if k not in c]
    added = [k for k in c if k not in b]
    type_changed, null_shift, card_shift = [], [], []
    for k in b:
        if k not in c:
            continue
        if _family(b[k].get("dtype")) != _family(c[k].get("dtype")):
            type_changed.append(k)
        dn = c[k].get("null_percentage", 0) - b[k].get("null_percentage", 0)
        if abs(dn) >= NULL_SHIFT_PP:
            null_shift.append({"column": k, "baseline": b[k].get("null_percentage", 0),
                               "current": c[k].get("null_percentage", 0), "delta_pp": round(dn, 2)})
        bu, cu = b[k].get("unique_count", 0), c[k].get("unique_count", 0)
        brows = max(baseline.get("total_rows", 1), 1)
        crows = max(current.get("total_rows", 1), 1)
        br, cr = bu / brows, cu / crows
        if br and abs(cr - br) / br >= UNIQUE_SHIFT_RATIO:
            card_shift.append({"column": k, "baseline_ratio": round(br, 4), "current_ratio": round(cr, 4)})
    changes = len(removed) + len(added) + len(type_changed) + len(null_shift) + len(card_shift)
    stable = len([k for k in b if k in c]) - len(type_changed)
    return {
        "removed": removed,
        "added": added,
        "type_changed": type_changed,
        "null_shift": null_shift,
        "cardinality_shift": card_shift,
        "row_delta": current.get("total_rows", 0) - baseline.get("total_rows", 0),
        "change_count": changes,
        "stability": round(stable / max(len(b), 1) * 100, 2),
        "breaking": bool(removed or type_changed),
    }
