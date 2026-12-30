"""Bounded inverse synthesis on parallel strips, followed by exact integer-grid realization.

A witness is a pair of Boolean assignments: the derived material is present
on one side of a boundary and absent on the other. Only one physical mask
changes there. A single witness describes an entire family of dimensions.
"""
from itertools import accumulate

import z3

from . import CompileError


def leaves(expr):
    if isinstance(expr, str):
        return {expr}
    return leaves(expr["left"]) | leaves(expr["right"])


def aliases(rule):
    return sorted(leaves(rule["expr"]) | {a for a in (rule["inner"], rule["exceptInside"]) if a})


def _predicate(expr, bits):
    if isinstance(expr, str):
        return bits[expr]
    a = _predicate(expr["left"], bits)
    b = _predicate(expr["right"], bits)
    match expr["op"]:
        case "AND":
            return z3.And(a, b)
        case "OR":
            return z3.Or(a, b)
        case "NOT":
            return z3.And(a, z3.Not(b))
        case "XOR":
            return z3.Xor(a, b)
        case _:
            raise CompileError("UNKNOWN_OPERATOR")


def _witnesses(expr):
    """Find one sensitizing assignment per input, without enumerating the truth table."""
    if isinstance(expr, str):
        yield expr, {expr}, set()
        return
    layers = sorted(leaves(expr))
    if len(layers) > 8:
        raise CompileError("MASK_BUDGET")
    bits = {name: z3.Bool(f"m{i}") for i, name in enumerate(layers)}
    on = _predicate(expr, bits)
    solver = z3.Solver()
    solver.set(timeout=500)
    solver.add(on)
    for name in layers:
        # In the adjacent strip, toggle only this input. Independent cofactor
        # checks also expose dead aliases such as B in A OR (A AND B).
        off = z3.substitute(on, (bits[name], z3.Not(bits[name])))
        result = solver.check(z3.Not(off))
        if result == z3.unknown:
            raise CompileError("SOLVER_UNKNOWN")
        if result == z3.unsat:
            raise CompileError("REDUNDANT_MASK")
        model = solver.model()
        material = {k for k, v in bits.items() if z3.is_true(model.eval(v, model_completion=True))}
        yield name, material, material ^ {name}


def _strips(columns):
    # Adjacent occupied strips on one layer become one physical rectangle.
    boxes = []
    for layer in sorted(set.union(*columns)):
        start = None
        for i, column in enumerate([*columns, set()]):
            if layer in column and start is None:
                start = i
            if layer not in column and start is not None:
                boxes.append([layer, start, 0, i, 1])
                start = None
    return boxes


def synthesize(rule):
    """Boxes reference grid line indices. Steps name distances, never coordinates."""
    measure = rule["measure"]
    families = []
    if measure == "enclosure":
        families.append(dict(pivot=rule["expr"], xSteps=["target", "width", "width"],
                             ySteps=["width"] * 3, boxes=[[rule["expr"], 0, 0, 3, 3],
                                                         [rule["inner"], 1, 1, 2, 2]]))
    else:
        for pivot, on, off in _witnesses(rule["expr"]):
            if measure == "spacing":
                spans, columns = ["width", "target", "width"], [on, off, on]
            elif measure == "width":
                spans, columns = ["grid", "target", "grid"], [off, on, off]
            else:
                raise CompileError("UNSUPPORTED_METRIC")
            families.append(dict(pivot=pivot, xSteps=spans, ySteps=["prl"], boxes=_strips(columns)))
    return dict(version=1, measure=measure, families=families, markerLayer=rule["exceptInside"])


def _coordinates(steps, sizes):
    # On strips all variables are fixed by the coverage target. Prefix sums
    # are the unique integer solution with origin zero, no floating rounding.
    return list(accumulate((sizes[step] for step in steps), initial=0))


def _instantiate(family, marker_layer, goal, grid):
    sizes = dict(grid=grid, width=goal["widthNm"], prl=goal["prlNm"], target=goal["targetNm"])
    if any(n <= 0 or n % grid for n in sizes.values()):
        raise CompileError("OFF_GRID")
    x = _coordinates(family["xSteps"], sizes)
    y = _coordinates(family["ySteps"], sizes)
    boxes = [[layer, x[l], y[b], x[r], y[t]] for layer, l, b, r, t in family["boxes"]]
    if goal["marker"] != "none":
        for side, i in [("left", 0), ("right", 2)]:
            if goal["marker"] in (side, "both"):
                boxes.append([marker_layer, x[i], y[0], x[i + 1], y[-1]])
    return boxes


def realize(ssp, coverage, layer_map, ordinal):
    """Associate all coverage goals with measured cases, reusing exact duplicates."""
    grid = coverage["gridNm"]
    cases = {}
    for family in ssp["families"]:
        for goal in coverage["goals"]:
            boxes = _instantiate(family, ssp["markerLayer"], goal, grid)
            for axis in ("X", "Y"):
                identity = (axis, family["pivot"], goal["widthNm"], goal["prlNm"],
                            goal["targetNm"], goal["marker"])
                if identity in cases:
                    old = cases[identity]
                    if (old["intent"], old["limitNm"]) != (goal["intent"], goal["limitNm"]):
                        raise CompileError("CONFLICTING_GOALS")
                    old["goals"].append(goal["key"])
                    continue
                oriented = boxes if axis == "X" else [[l, b, x, t, r] for l, x, b, r, t in boxes]
                cases[identity] = dict(cell=f"Q{ordinal:04}_{len(cases)+1:04}_{axis}_{goal['intent']}",
                                       axis=axis, pivot=family["pivot"], goals=[goal["key"]],
                                       boxes=oriented, **{k: goal[k] for k in (
                                           "intent", "limitNm", "targetNm", "widthNm", "prlNm", "marker")})
    return dict(version=1, dbuNm=1, gridNm=grid, layerMap=layer_map, cases=list(cases.values()))
