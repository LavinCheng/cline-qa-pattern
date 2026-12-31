"""Tests for the versioned Operator & Recipe SDK and contract validation harness."""
import json
import unittest

from engine.compiler import frontend, symbolic
from engine.compiler.sdk import (
    SDK_VERSION,
    OperatorSpec,
    RecipeSpec,
    SdkError,
    default_registry,
    validate_recipe_contract,
)


class SdkTests(unittest.TestCase):
    def test_default_registry_manifest_and_gates(self):
        reg = default_registry()
        manifest = reg.export_manifest()
        self.assertEqual(manifest, json.loads(json.dumps(manifest)))
        self.assertEqual(manifest["sdkVersion"], SDK_VERSION)
        self.assertFalse(manifest["allowUnreviewed"])
        op_names = {op["name"] for op in manifest["operators"]}
        self.assertTrue({"AND", "OR", "XOR", "NOT", "width", "spacing", "enclosure"}.issubset(op_names))
        self.assertEqual({r["name"] for r in manifest["recipes"]}, {"strip_width", "strip_spacing", "box_enclosure"})

        # Unreviewed extension is blocked in production mode
        unreviewed = OperatorSpec(
            name="notch",
            sdk_version=SDK_VERSION,
            version="0.1.0",
            kind="measure",
            inputs=("region",),
            output="distance_nm",
            units="nm",
            supported_shapes=("orthogonal_polygon",),
            supports_measure=True,
            supports_inverse=True,
            supports_verify=True,
            reviewed=False,
        )
        with self.assertRaisesRegex(SdkError, "UNREVIEWED_EXTENSION"):
            reg.register_operator(unreviewed)

        # Wrong SDK version is blocked even in dev mode
        dev = default_registry(allow_unreviewed=True)
        wrong_sdk = OperatorSpec(**{**unreviewed.__dict__, "sdk_version": SDK_VERSION + 1})
        with self.assertRaisesRegex(SdkError, "SDK_VERSION_MISMATCH"):
            dev.register_operator(wrong_sdk)

        # Duplicate built-in name cannot be shadowed
        shadow = OperatorSpec(**{**unreviewed.__dict__, "name": "width", "reviewed": True})
        with self.assertRaisesRegex(SdkError, "DUPLICATE_EXTENSION"):
            dev.register_operator(shadow)

        # Recipe depending on an operator lacking inverse/verify capability is rejected
        measure_only = OperatorSpec(
            name="density",
            sdk_version=SDK_VERSION,
            version="1.0.0",
            kind="measure",
            inputs=("region",),
            output="distance_nm",
            units="none",
            supported_shapes=("orthogonal_box",),
            supports_measure=True,
            supports_inverse=False,
            supports_verify=True,
            reviewed=True,
        )
        dev.register_operator(measure_only)
        bad_recipe = RecipeSpec(
            name="density_recipe",
            sdk_version=SDK_VERSION,
            version="1.0.0",
            measure="density",
            required_operators=("density",),
            synthesize=symbolic.synthesize,
            reviewed=True,
        )
        with self.assertRaisesRegex(SdkError, "CAPABILITY_MISMATCH"):
            dev.register_recipe(bad_recipe)

    def test_validate_recipe_contract_passes_good_and_rejects_broken_recipes(self):
        reg = default_registry()
        doc = frontend.parse_document(
            "Grid: 5 nm\n- S1: spacing((A AND B) NOT C) >= 20 nm\n  when width >= 40 nm\n  except both inside WAIVE\n"
        )
        rule = doc["entries"][0]["rule"]

        candidate = RecipeSpec(
            name="custom.spacing",
            sdk_version=SDK_VERSION,
            version="1.0.0",
            measure="spacing",
            required_operators=("spacing", "AND", "NOT", "when_width", "except_inside"),
            synthesize=symbolic.synthesize,
            reviewed=False,
        )
        passed = validate_recipe_contract(reg, candidate, [rule], 5)
        self.assertEqual(passed["status"], "PASSED")
        self.assertEqual(len(passed["checks"]), 4)

        # Non-deterministic recipe is caught immediately
        calls = 0

        def flaky(r):
            nonlocal calls
            calls += 1
            ssp = symbolic.synthesize(r)
            if calls % 2 == 0:
                ssp["families"] = list(reversed(ssp["families"]))
            return ssp

        flaky_recipe = RecipeSpec(**{**candidate.__dict__, "name": "flaky.spacing", "synthesize": flaky})
        failed = validate_recipe_contract(reg, flaky_recipe, [rule], 5)
        self.assertEqual(failed["status"], "FAILED")
        self.assertEqual(failed["error"], "NON_DETERMINISTIC")

        # Recipe generating invalid geometry is caught by independent verification
        def broken(r):
            ssp = symbolic.synthesize(r)
            ssp["families"][0]["boxes"] = [["A", 0, 0, 3, 1]]
            return ssp

        broken_recipe = RecipeSpec(**{**candidate.__dict__, "name": "broken.spacing", "synthesize": broken})
        failed_geo = validate_recipe_contract(reg, broken_recipe, [rule], 5)
        self.assertEqual(failed_geo["status"], "FAILED")
        self.assertEqual(failed_geo["error"], "VERIFY_TOPOLOGY")


if __name__ == "__main__":
    unittest.main()
