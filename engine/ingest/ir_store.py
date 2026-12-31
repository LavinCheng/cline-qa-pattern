"""Versioned Rule IR review/freeze state machine with exact rational unit checks.

Lifecycle: EXTRACTED -> DRAFT -> REVIEW_REQUIRED -> FROZEN.
Cross-checks model-proposed operators, values/units and exception clauses against
source_map evidence so misinterpretations cannot be frozen silently.
"""
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import uuid

from . import IrStoreError

STATES = ("EXTRACTED", "DRAFT", "REVIEW_REQUIRED", "FROZEN")
_STRICT_TEXT_RE = re.compile(r"(?:>|大于|strictly\s+greater)", re.I)
_EXCEPT_TEXT_RE = re.compile(r"(?:except|unless|豁免|除外)", re.I)
_NUM_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(nm|um|µm|μm|纳米|微米)", re.I)


def to_nm_decimal(value: str | int | float, unit: str) -> Decimal:
    """Exact Decimal conversion to nanometers (no floating-point rounding)."""
    u = unit.lower()
    if u in ("nm", "纳米"):
        factor = Decimal(1)
    elif u in ("um", "µm", "μm", "微米"):
        factor = Decimal(1000)
    else:
        raise IrStoreError("UNIT_UNSUPPORTED")
    return Decimal(str(value)) * factor


def grid_neighbors_exact(value: str | int | float, unit: str, op: str, grid_nm: int) -> dict:
    """Compute exact grid-reachable neighbors without fabricating off-grid equalities."""
    if op not in (">=", ">") or grid_nm <= 0:
        raise IrStoreError("INVALID_BOUND")
    exact_nm = to_nm_decimal(value, unit)
    g = Decimal(grid_nm)
    ratio = exact_nm / g
    exact_on_grid = (exact_nm % g == 0)
    if op == ">=":
        first = math.ceil(ratio) * grid_nm
    else:
        first = (math.floor(ratio) + 1) * grid_nm
    return {
        "exactNm": str(exact_nm.normalize()),
        "gridNm": grid_nm,
        "op": op,
        "exactEqualityReachable": exact_on_grid and op == ">=",
        "firstGoodNm": first,
        "belowNm": first - grid_nm,
        "aboveNm": first + grid_nm,
    }


def _lookup_evidence_text(source_map: dict, evidence_ids: list[str]) -> str:
    if not evidence_ids:
        raise IrStoreError("INVALID_EVIDENCE")
    parts = []
    for eid in evidence_ids:
        if eid not in source_map:
            raise IrStoreError("INVALID_EVIDENCE")
        parts.append(source_map[eid]["text"])
    return " ".join(parts)


class IrStore:
    """Controlled JSON store for rule extraction, evidence verification and engineer freeze."""

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._index_path = self.root / "index.json"
        if not self._index_path.exists():
            self._save_index({"documents": {}, "rules": {}, "dependents": {}})

    def _load_index(self) -> dict:
        return json.loads(self._index_path.read_text(encoding="utf-8"))

    def _save_index(self, data: dict) -> None:
        self._index_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def register_extraction(self, extraction: dict) -> str:
        """Store an extracted DOCX evidence package under a random documentRef."""
        doc_ref = uuid.uuid4().hex
        idx = self._load_index()
        record = {
            "documentRef": doc_ref,
            "state": "EXTRACTED",
            "tables": extraction["tables"],
            "sourceMap": extraction["sourceMap"],
            "issues": extraction["issues"],
        }
        (self.root / f"doc_{doc_ref}.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        idx["documents"][doc_ref] = {"state": "EXTRACTED", "issueCount": len(extraction["issues"])}
        self._save_index(idx)
        return doc_ref

    def propose_ir(
        self,
        rule_id: str,
        doc_ref: str,
        proposed_ir: dict,
        *,
        grid_nm: int = 1,
    ) -> dict:
        """Validate a proposed Rule IR against the extracted source_map and persist a DRAFT/REVIEW_REQUIRED revision."""
        doc_path = self.root / f"doc_{doc_ref}.json"
        if not doc_path.is_file():
            raise IrStoreError("UNKNOWN_DOCUMENT")
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        source_map = doc["sourceMap"]

        evidence = proposed_ir.get("evidence", {})
        if not isinstance(evidence, dict) or not evidence:
            raise IrStoreError("INVALID_EVIDENCE")

        # Confirm every cited evidence ID exists in source_map.
        for field_name, eids in evidence.items():
            if not isinstance(eids, list) or not eids:
                raise IrStoreError("INVALID_EVIDENCE")
            _lookup_evidence_text(source_map, eids)

        open_issues = [dict(i) for i in doc["issues"] if i["status"] == "OPEN"]

        def add_issue(code: str, field_name: str, detail: str) -> None:
            open_issues.append({
                "issueId": f"R{len(open_issues) + 1:03}",
                "code": code,
                "field": field_name,
                "detail": detail,
                "status": "OPEN",
            })

        # Cross-check operator against cited text.
        check = proposed_ir.get("check", {})
        op = check.get("op")
        if op not in (">=", ">"):
            raise IrStoreError("INVALID_BOUND")
        if "check.op" in evidence:
            op_text = _lookup_evidence_text(source_map, evidence["check.op"])
            mentions_inclusive = ("含等号" in op_text) or (">=" in op_text) or ("≥" in op_text)
            mentions_strict = bool(_STRICT_TEXT_RE.search(op_text))
            if op == ">" and mentions_inclusive and not mentions_strict:
                add_issue("EVIDENCE_MISMATCH", "check.op", "Model proposed '>' but evidence states inclusive '>='")
            elif op == ">=" and mentions_strict and not mentions_inclusive:
                add_issue("EVIDENCE_MISMATCH", "check.op", "Model proposed '>=' but evidence states strict '>'")

        # Cross-check exception clauses: if cited evidence mentions an exception, IR must not drop it.
        if "except" in evidence:
            exc_text = _lookup_evidence_text(source_map, evidence["except"])
            if _EXCEPT_TEXT_RE.search(exc_text) and not proposed_ir.get("except"):
                add_issue("EVIDENCE_MISMATCH", "except", "Evidence mentions exception/waiver but IR except list is empty")

        # Compute exact Decimal unit conversion & reachable neighbors.
        bound_name = check.get("bound")
        params = proposed_ir.get("parameters", {})
        if bound_name not in params:
            raise IrStoreError("MISSING_PARAMETER")
        param = params[bound_name]
        neighbors = grid_neighbors_exact(param["value"], param["unit"], op, grid_nm)

        if "check.bound" in evidence:
            bound_text = _lookup_evidence_text(source_map, evidence["check.bound"])
            matches = _NUM_UNIT_RE.findall(bound_text)
            if matches:
                ev_values = {to_nm_decimal(num, unit) for num, unit in matches}
                prop_nm = Decimal(neighbors["exactNm"])
                if prop_nm not in ev_values:
                    add_issue("EVIDENCE_MISMATCH", "check.bound", f"Proposed {prop_nm} nm not found in cited evidence")

        idx = self._load_index()
        prev_rev = idx["rules"].get(rule_id, {}).get("latestRevision", 0)
        revision = prev_rev + 1
        state = "REVIEW_REQUIRED" if open_issues else "DRAFT"

        record = {
            "ruleId": rule_id,
            "revision": revision,
            "documentRef": doc_ref,
            "state": state,
            "ir": proposed_ir,
            "gridNeighbors": neighbors,
            "openIssues": open_issues,
            "reviewer": None,
        }
        (self.root / f"rule_{rule_id}_r{revision}.json").write_text(
            json.dumps(record, indent=2) + "\n", encoding="utf-8"
        )
        idx["rules"][rule_id] = {"latestRevision": revision, "state": state}
        self._save_index(idx)
        return record

    def _load_rule(self, rule_id: str, revision: int) -> dict:
        p = self.root / f"rule_{rule_id}_r{revision}.json"
        if not p.is_file():
            raise IrStoreError("RULE_NOT_FOUND")
        return json.loads(p.read_text(encoding="utf-8"))

    def register_dependent(self, rule_id: str, revision: int, artifact_id: str) -> None:
        idx = self._load_index()
        key = f"{rule_id}@{revision}"
        deps = idx["dependents"].setdefault(key, [])
        deps.append({"artifactId": artifact_id, "status": "ACTIVE"})
        self._save_index(idx)

    def get_dependents(self, rule_id: str, revision: int) -> list[dict]:
        idx = self._load_index()
        return list(idx["dependents"].get(f"{rule_id}@{revision}", []))

    def resolve_issue(
        self,
        rule_id: str,
        expected_revision: int,
        issue_id: str,
        resolution: str,
        actor: str,
    ) -> dict:
        idx = self._load_index()
        latest = idx["rules"].get(rule_id, {}).get("latestRevision")
        if latest != expected_revision:
            raise IrStoreError("REVISION_CONFLICT")
        prev = self._load_rule(rule_id, expected_revision)
        new_issues = []
        found = False
        for issue in prev["openIssues"]:
            if issue["issueId"] == issue_id:
                found = True
                continue
            new_issues.append(issue)
        if not found:
            raise IrStoreError("ISSUE_NOT_FOUND")
        revision = expected_revision + 1
        state = "REVIEW_REQUIRED" if new_issues else "DRAFT"
        record = {
            **prev,
            "revision": revision,
            "state": state,
            "openIssues": new_issues,
            "lastResolution": {"issueId": issue_id, "resolution": resolution, "actor": actor},
        }
        (self.root / f"rule_{rule_id}_r{revision}.json").write_text(
            json.dumps(record, indent=2) + "\n", encoding="utf-8"
        )
        idx["rules"][rule_id] = {"latestRevision": revision, "state": state}
        self._save_index(idx)
        return record

    def freeze_rule(
        self,
        rule_id: str,
        expected_revision: int,
        *,
        reviewer: str,
        role: str,
    ) -> dict:
        if role not in ("engineer", "maintainer"):
            raise IrStoreError("FORBIDDEN")
        idx = self._load_index()
        latest = idx["rules"].get(rule_id, {}).get("latestRevision")
        if latest != expected_revision:
            raise IrStoreError("REVISION_CONFLICT")
        rec = self._load_rule(rule_id, expected_revision)
        if rec["openIssues"]:
            raise IrStoreError("OPEN_ISSUES")
        rec["state"] = "FROZEN"
        rec["reviewer"] = reviewer
        (self.root / f"rule_{rule_id}_r{expected_revision}.json").write_text(
            json.dumps(rec, indent=2) + "\n", encoding="utf-8"
        )
        # Invalidate dependents on any earlier revision of this rule.
        for r in range(1, expected_revision):
            key = f"{rule_id}@{r}"
            for dep in idx["dependents"].get(key, []):
                dep["status"] = "STALE"
        idx["rules"][rule_id] = {"latestRevision": expected_revision, "state": "FROZEN"}
        self._save_index(idx)
        return rec
