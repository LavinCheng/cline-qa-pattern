"""Versioned Operator & Recipe SDK for private extensions and contract validation.

Production sessions only accept reviewed extensions matching SDK_VERSION and
verified against deterministic round-trip and fault-injection contracts.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Callable

from engine.patterns import write_gds
from . import coverage, symbolic
from .benchmark import inject_faults
from .verify import VerificationError, verify

SDK_VERSION = 1

_OP_NAME = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,31}$")
_RECIPE_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,31}$")
_SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_VALID_KINDS = {"region", "measure", "predicate"}
_VALID_UNITS = {"nm", "nm2", "none"}


class SdkError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class OperatorSpec:
    name: str
    sdk_version: int
    version: str
    kind: str
    inputs: tuple[str, ...]
    output: str
    units: str
    supported_shapes: tuple[str, ...]
    supports_measure: bool
    supports_inverse: bool
    supports_verify: bool
    reviewed: bool = False
    builtin: bool = False


@dataclass(frozen=True)
class RecipeSpec:
    name: str
    sdk_version: int
    version: str
    measure: str
    required_operators: tuple[str, ...]
    synthesize: Callable[[dict], dict]
    reviewed: bool = False
    builtin: bool = False


class ExtensionRegistry:
    """Holds validated operators and recipes with strict review and version gates."""

    def __init__(self, *, allow_unreviewed: bool = False):
        self._allow_unreviewed = allow_unreviewed
        self._operators: dict[str, OperatorSpec] = {}
        self._recipes: dict[str, RecipeSpec] = {}

    def register_operator(self, spec: OperatorSpec) -> None:
        if spec.sdk_version != SDK_VERSION:
            raise SdkError("SDK_VERSION_MISMATCH")
        if (not _OP_NAME.fullmatch(spec.name) or not _SEMVER.fullmatch(spec.version)
                or spec.kind not in _VALID_KINDS or spec.units not in _VALID_UNITS
                or not spec.inputs or not spec.output or not spec.supported_shapes):
            raise SdkError("INVALID_SPEC")
        if not spec.reviewed and not self._allow_unreviewed:
            raise SdkError("UNREVIEWED_EXTENSION")
        if spec.name in self._operators:
            raise SdkError("DUPLICATE_EXTENSION")
        self._operators[spec.name] = spec

    def register_recipe(self, spec: RecipeSpec) -> None:
        if spec.sdk_version != SDK_VERSION:
            raise SdkError("SDK_VERSION_MISMATCH")
        if (not _RECIPE_NAME.fullmatch(spec.name) or not _SEMVER.fullmatch(spec.version)
                or not spec.measure or not spec.required_operators or not callable(spec.synthesize)):
            raise SdkError("INVALID_SPEC")
        if not spec.reviewed and not self._allow_unreviewed:
            raise SdkError("UNREVIEWED_EXTENSION")
        if spec.name in self._recipes:
            raise SdkError("DUPLICATE_EXTENSION")
        for op_name in spec.required_operators:
            op = self._operators.get(op_name)
            if op is None:
                raise SdkError("MISSING_OPERATOR")
            if not (op.supports_measure and op.supports_inverse and op.supports_verify):
                raise SdkError("CAPABILITY_MISMATCH")
        self._recipes[spec.name] = spec

    def get_operator(self, name: str) -> OperatorSpec | None:
        return self._operators.get(name)

    def get_recipe(self, name: str) -> RecipeSpec | None:
        return self._recipes.get(name)

    def export_manifest(self) -> dict:
        return {
            "sdkVersion": SDK_VERSION,
            "allowUnreviewed": self._allow_unreviewed,
            "operators": [
                {
                    "name": op.name,
                    "version": op.version,
                    "kind": op.kind,
                    "inputs": list(op.inputs),
                    "output": op.output,
                    "units": op.units,
                    "supportedShapes": list(op.supported_shapes),
                    "capabilities": {
                        "measure": op.supports_measure,
                        "inverse": op.supports_inverse,
                        "verify": op.supports_verify,
                    },
                    "reviewed": op.reviewed,
                    "builtin": op.builtin,
                }
                for _, op in sorted(self._operators.items())
            ],
            "recipes": [
                {
                    "name": rec.name,
                    "version": rec.version,
                    "measure": rec.measure,
                    "requiredOperators": list(rec.required_operators),
                    "reviewed": rec.reviewed,
                    "builtin": rec.builtin,
                }
                for _, rec in sorted(self._recipes.items())
            ],
        }


def default_registry(*, allow_unreviewed: bool = False) -> ExtensionRegistry:
    """Create a registry pre-loaded with the reviewed core QA compiler operators and recipes."""
    reg = ExtensionRegistry(allow_unreviewed=allow_unreviewed)
    for name in ("AND", "OR", "XOR", "NOT"):
        reg.register_operator(OperatorSpec(
            name=name,
            sdk_version=SDK_VERSION,
            version="1.0.0",
            kind="region",
            inputs=("region", "region"),
            output="region",
            units="none",
            supported_shapes=("orthogonal_box",),
            supports_measure=True,
            supports_inverse=True,
            supports_verify=True,
            reviewed=True,
            builtin=True,
        ))
    for name, inputs in (("width", ("region",)), ("spacing", ("region",)), ("enclosure", ("region", "region"))):
        reg.register_operator(OperatorSpec(
            name=name,
            sdk_version=SDK_VERSION,
            version="1.0.0",
            kind="measure",
            inputs=inputs,
            output="distance_nm",
            units="nm",
            supported_shapes=("orthogonal_box",),
            supports_measure=True,
            supports_inverse=True,
            supports_verify=True,
            reviewed=True,
            builtin=True,
        ))
    for name, inputs in (
        ("when_width", ("region",)),
        ("when_prl", ("region",)),
        ("except_inside", ("region", "region")),
    ):
        reg.register_operator(OperatorSpec(
            name=name,
            sdk_version=SDK_VERSION,
            version="1.0.0",
            kind="predicate",
            inputs=inputs,
            output="boolean",
            units="none",
            supported_shapes=("orthogonal_box",),
            supports_measure=True,
            supports_inverse=True,
            supports_verify=True,
            reviewed=True,
            builtin=True,
        ))

    reg.register_recipe(RecipeSpec(
        name="strip_width",
        sdk_version=SDK_VERSION,
        version="1.0.0",
        measure="width",
        required_operators=("width", "AND", "OR", "XOR", "NOT"),
        synthesize=symbolic.synthesize,
        reviewed=True,
        builtin=True,
    ))
    reg.register_recipe(RecipeSpec(
        name="strip_spacing",
        sdk_version=SDK_VERSION,
        version="1.0.0",
        measure="spacing",
        required_operators=("spacing", "AND", "OR", "XOR", "NOT", "when_width", "when_prl", "except_inside"),
        synthesize=symbolic.synthesize,
        reviewed=True,
        builtin=True,
    ))
    reg.register_recipe(RecipeSpec(
        name="box_enclosure",
        sdk_version=SDK_VERSION,
        version="1.0.0",
        measure="enclosure",
        required_operators=("enclosure",),
        synthesize=symbolic.synthesize,
        reviewed=True,
        builtin=True,
    ))
    return reg


def validate_recipe_contract(
    registry: ExtensionRegistry,
    recipe: RecipeSpec,
    sample_rules: list[dict],
    grid_nm: int,
) -> dict:
    """Validate a candidate recipe in isolation before approval and registration."""
    checks: list[dict] = []

    def fail(step: str, code: str) -> dict:
        checks.append({"step": step, "passed": False, "error": code})
        return {"status": "FAILED", "recipe": recipe.name, "error": code, "checks": checks}

    # 1. Static spec and operator dependency check using a scratch dev registry.
    scratch = ExtensionRegistry(allow_unreviewed=True)
    for op_name in sorted(registry._operators):
        scratch.register_operator(registry._operators[op_name])
    try:
        scratch.register_recipe(recipe)
    except SdkError as err:
        return fail("spec_and_dependencies", err.code)
    checks.append({"step": "spec_and_dependencies", "passed": True})

    if not sample_rules:
        return fail("sample_rules", "EMPTY_SAMPLES")

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        total_cases = 0
        total_faults = 0
        for idx, rule in enumerate(sample_rules, 1):
            if rule.get("measure") != recipe.measure:
                return fail("measure_match", "MEASURE_MISMATCH")
            # 2. Determinism check
            first = recipe.synthesize(rule)
            second = recipe.synthesize(rule)
            if json.dumps(first, sort_keys=True) != json.dumps(second, sort_keys=True):
                return fail("determinism", "NON_DETERMINISTIC")

            # 3. Realize, write GDS, and independently verify
            cov = coverage.plan(rule, grid_nm)
            layers = {k: [i, 0] for i, k in enumerate(symbolic.aliases(rule), 1)}
            pattern = symbolic.realize(first, cov, layers, idx)
            gds_path = root / f"sample_{idx}.gds"
            write_gds(pattern, gds_path)
            try:
                evidence = verify(rule, pattern, gds_path)
            except VerificationError as err:
                return fail("independent_verify", err.code)
            total_cases += len(evidence)

            # 4. Fault injection must yield zero false accepts
            faults = inject_faults(rule, pattern, gds_path, root)
            if any(not f["caught"] for f in faults):
                return fail("fault_injection", "FALSE_ACCEPT")
            total_faults += len(faults)

    checks.append({"step": "determinism", "passed": True})
    checks.append({"step": "independent_verify", "passed": True, "cases": total_cases})
    checks.append({"step": "fault_injection", "passed": True, "faultsCaught": total_faults})
    return {"status": "PASSED", "recipe": recipe.name, "version": recipe.version, "checks": checks}
