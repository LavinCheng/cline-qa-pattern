"""Deterministic local boundary and condition coverage, all distances in integer nm."""
from . import CompileError


def first_on_grid(bound, op, grid):
    """Least grid multiple satisfying >= or >, including off-grid thresholds."""
    if op not in (">", ">=") or grid <= 0:
        raise CompileError("INVALID_BOUND")
    return ((bound + (op == ">") + grid - 1) // grid) * grid


def plan(rule, grid):
    """Plan before any drawing. Each control keeps the target gap and its partner fixed."""
    goals, controls = [], []
    guards = {c["metric"]: first_on_grid(c["valueNm"], c["op"], grid)
              for c in rule["when"]}
    base = first_on_grid(rule["limitNm"], rule["op"], grid)
    tiers = [(first_on_grid(t["widthNm"], ">=", grid), t["limitNm"])
             for t in rule["tiers"]]
    if "width" in guards:
        width = guards["width"]
    else:
        width = min(2 * base, tiers[0][0] - grid) if tiers else 2 * base
    bands = [(width, rule["limitNm"]), *tiers]
    if width < grid or any(a[0] >= b[0] for a, b in zip(bands, bands[1:])):
        raise CompileError("UNREACHABLE_BAND")
    prl = guards.get("prl", 2 * max(w for w, _ in bands))

    def add(purpose, w, p, limit, n, label, marker="none"):
        if n <= 0:
            raise CompileError("NO_POSITIVE_BAD")
        key = f"G{len(goals) + 1:03}"
        goals.append(dict(key=key, purpose=purpose, widthNm=w, prlNm=p,
                          limitNm=limit, targetNm=n, intent=label, marker=marker))
        return key

    def compare(kind, a, b):
        controls.append(dict(kind=kind, a=a, b=b))

    for index, (w, limit) in enumerate(bands):
        edge = first_on_grid(limit, rule["op"], grid)
        bad = add("below", w, prl, limit, edge - grid, "BAD")
        good = add("at", w, prl, limit, edge, "GOOD")
        add("above", w, prl, limit, edge + grid, "GOOD")
        compare("boundary", bad, good)
        if rule["exceptInside"]:
            exempt = add("both_inside", w, prl, limit, edge - grid, "EXEMPT", "both")
            for side in ("left", "right"):
                one = add("one_inside", w, prl, limit, edge - grid, "BAD", side)
                compare("exception_" + side, one, exempt)
        if "prl" in guards:
            if prl <= grid:
                raise CompileError("NO_POSITIVE_PRL_CONTROL")
            low = add("prl_off", w, prl - grid, limit, edge - grid, "INACTIVE")
            compare("prl", low, bad)
        if index == 0:
            if "width" in guards:
                if w <= grid:
                    raise CompileError("NO_POSITIVE_WIDTH_CONTROL")
                low = add("width_off", w - grid, prl, limit, edge - grid, "INACTIVE")
                compare("width", low, bad)
            continue

        # At the tier boundary, a common gap must discriminate the two limits.
        old_limit = bands[index - 1][1]
        old_edge = first_on_grid(old_limit, rule["op"], grid)
        if old_edge == edge:
            raise CompileError("INDISTINGUISHABLE_TIER")
        gap = min(old_edge, edge)
        prev = add("tier_before", w - grid, prl, old_limit, gap,
                   "GOOD" if gap == old_edge else "BAD")
        after = add("tier_after", w, prl, limit, gap, "GOOD" if gap == edge else "BAD")
        compare("tier", prev, after)
    return dict(version=1, gridNm=grid, goals=goals, controls=controls)
