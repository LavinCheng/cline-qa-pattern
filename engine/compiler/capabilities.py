"""Machine-readable compiler capability manifest and sanitized gap analyzer.

Separates measurement, inverse synthesis and independent verification support
so callers can inspect compiler boundaries without leaking raw PDK text.
"""
from collections import Counter

from . import CompileError, coverage, frontend, symbolic
from .frontend import DocumentError

CAPABILITIES = {
    "version": 1,
    "dialect": "qa-batch-v1",
    "limits": {
        "maxDocumentBytes": 4 * 1024 * 1024,
        "maxLineLength": 2048,
        "maxRules": 4096,
        "maxDefinitions": 256,
        "maxExpansionDepth": 16,
        "maxAstNodes": 127,
        "maxTiers": 8,
        "maxPhysicalMasks": 8,
        "minSizeNm": 1,
        "maxSizeNm": 10000,
    },
    "measures": {
        "width": {"measure": True, "inverseSynthesis": True, "independentVerify": True, "clauses": []},
        "spacing": {
            "measure": True,
            "inverseSynthesis": True,
            "independentVerify": True,
            "clauses": ["when.width", "when.prl", "tier.width", "exceptInside"],
        },
        "enclosure": {"measure": True, "inverseSynthesis": True, "independentVerify": True, "clauses": []},
    },
    "booleanOperators": {
        "AND": {"measure": True, "inverseSynthesis": True, "independentVerify": True},
        "OR": {"measure": True, "inverseSynthesis": True, "independentVerify": True},
        "XOR": {"measure": True, "inverseSynthesis": True, "independentVerify": True},
        "NOT": {"measure": True, "inverseSynthesis": True, "independentVerify": True, "semantics": "binary_difference"},
    },
    "comparisons": [">=", ">"],
    "intents": ["GOOD", "BAD", "EXEMPT", "INACTIVE"],
    "controls": ["boundary", "width", "prl", "tier", "exception_left", "exception_right"],
    "contracts": ["rule", "coverage", "ssp", "pattern", "manifest"],
}

_ERROR_ROUTING = {
    "NEED_LIMIT": "REVIEW_SEMANTICS",
    "AMBIGUOUS": "REVIEW_SEMANTICS",
    "BAD_ID": "REVIEW_SEMANTICS",
    "DUPLICATE_ID": "REVIEW_SEMANTICS",
    "UNIT_OR_RANGE": "REVIEW_SEMANTICS",
    "BAD_GRID": "REVIEW_SEMANTICS",
    "BAD_DEFINITION": "REVIEW_SEMANTICS",
    "LAYER_CYCLE": "REVIEW_SEMANTICS",
    "BAD_TABLE": "REVIEW_SEMANTICS",
    "RULE_IN_HEADING": "REVIEW_SEMANTICS",
    "ORPHAN_CLAUSE": "REVIEW_SEMANTICS",
    "UNRECOGNIZED_LINE": "REVIEW_SEMANTICS",
    "BAD_DIRECTIVE": "REVIEW_SEMANTICS",
    "BAD_LAYER": "REVIEW_SEMANTICS",
    "AMBIGUOUS_LAYER": "REVIEW_SEMANTICS",
    "BAD_ENCLOSURE": "REVIEW_SEMANTICS",
    "BAD_MARKER": "REVIEW_SEMANTICS",
    "BAD_WHEN": "REVIEW_SEMANTICS",
    "BAD_TIER": "REVIEW_SEMANTICS",
    "REDUNDANT_MASK": "REVIEW_SEMANTICS",
    "NO_POSITIVE_BAD": "REVIEW_SEMANTICS",
    "NO_POSITIVE_WIDTH_CONTROL": "REVIEW_SEMANTICS",
    "NO_POSITIVE_PRL_CONTROL": "REVIEW_SEMANTICS",
    "UNREACHABLE_BAND": "REVIEW_SEMANTICS",
    "INDISTINGUISHABLE_TIER": "REVIEW_SEMANTICS",
    "UNSUPPORTED": "EXTEND_OPERATOR",
    "BAD_CLAUSE": "EXTEND_OPERATOR",
    "MASK_BUDGET": "EXTEND_OPERATOR",
    "LAYER_DEPTH": "EXTEND_OPERATOR",
    "LAYER_SIZE": "EXTEND_OPERATOR",
    "SOLVER_UNKNOWN": "EXTEND_OPERATOR",
}


def route_error(code: str) -> str:
    """Classify an error code into a sanitized remediation route."""
    return _ERROR_ROUTING.get(code, "REVIEW_SEMANTICS")


def inspect_capabilities() -> dict:
    """Return a deep-safe JSON-serializable snapshot of compiler capabilities."""
    return {
        "version": CAPABILITIES["version"],
        "dialect": CAPABILITIES["dialect"],
        "limits": dict(CAPABILITIES["limits"]),
        "measures": {k: {**v, "clauses": list(v["clauses"])} for k, v in CAPABILITIES["measures"].items()},
        "booleanOperators": {k: dict(v) for k, v in CAPABILITIES["booleanOperators"].items()},
        "comparisons": list(CAPABILITIES["comparisons"]),
        "intents": list(CAPABILITIES["intents"]),
        "controls": list(CAPABILITIES["controls"]),
        "contracts": list(CAPABILITIES["contracts"]),
    }


def analyze_document(source: str) -> dict:
    """Dry-run parse, coverage planning and inverse witness checks without writing GDS.

    Returns sanitized gap statistics and per-rule routing, never raw PDK text.
    """
    try:
        doc = frontend.parse_document(source)
    except DocumentError as err:
        return {
            "version": 1,
            "status": "DOCUMENT_ERROR",
            "error": err.code,
            "line": err.line,
            "route": route_error(err.code),
        }

    routes = Counter()
    errors = Counter()
    measures = Counter()
    items = []
    ready = 0

    for entry in doc["entries"]:
        base = {
            "id": entry["id"],
            "sourceLine": entry["sourceLine"],
            "endLine": entry["endLine"],
        }
        if "error" in entry:
            code = entry["error"]
            route = route_error(code)
            errors[code] += 1
            routes[route] += 1
            items.append({**base, "status": "GAP", "error": code, "route": route})
            continue

        rule = entry["rule"]
        try:
            cov = coverage.plan(rule, doc["gridNm"])
            ssp = symbolic.synthesize(rule)
        except CompileError as err:
            route = route_error(err.code)
            errors[err.code] += 1
            routes[route] += 1
            items.append({**base, "status": "GAP", "error": err.code, "route": route})
            continue

        ready += 1
        measures[rule["measure"]] += 1
        routes["REUSE"] += 1
        items.append({
            **base,
            "status": "READY",
            "route": "REUSE",
            "measure": rule["measure"],
            "goals": len(cov["goals"]),
            "controls": len(cov["controls"]),
            "families": len(ssp["families"]),
            "masks": len(symbolic.aliases(rule)),
        })

    total = len(doc["entries"])
    gaps = total - ready
    status = "READY" if gaps == 0 else ("PARTIAL" if ready > 0 else "BLOCKED")
    return {
        "version": 1,
        "status": status,
        "gridNm": doc["gridNm"],
        "summary": {
            "total": total,
            "ready": ready,
            "gaps": gaps,
            "routes": dict(sorted(routes.items())),
            "errors": dict(sorted(errors.items())),
            "measures": dict(sorted(measures.items())),
        },
        "items": items,
    }
