"""Tests for seeded synthetic benchmark generation and mutation fault injection."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from engine.compiler.benchmark import run_benchmark

ROOT = Path(__file__).resolve().parents[1]


class BenchmarkTests(unittest.TestCase):
    def test_seeded_benchmark_is_deterministic_with_zero_false_accepts(self):
        first = run_benchmark(seed=101, count=12)
        second = run_benchmark(seed=101, count=12)
        self.assertEqual(first, second)
        self.assertTrue(first["passed"])
        self.assertEqual(first["falseAccepts"], 0)
        self.assertEqual(first["statusMismatches"], 0)
        self.assertGreater(first["casesVerified"], 100)
        self.assertGreater(first["faultsInjected"], 30)
        self.assertEqual(first["faultsCaught"], first["faultsInjected"])
        for kind in ("swap_intent", "shift_box", "drop_tier", "drop_when", "drop_exception"):
            self.assertGreater(first["faultsByKind"].get(kind, 0), 0, kind)

    def test_benchmark_cli_isolated_mode(self):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "engine/compiler/benchmark.py"), "--seed", "7", "--count", "6"],
            capture_output=True,
            text=True,
            check=True,
        )
        report = json.loads(proc.stdout)
        self.assertTrue(report["passed"])
        self.assertEqual(report["documents"], 6)
        self.assertEqual(report["falseAccepts"], 0)


if __name__ == "__main__":
    unittest.main()
