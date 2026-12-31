"""Tests for scripts/install-batch.py workspace plugin installer."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("install_batch", ROOT / "scripts/install-batch.py")
install_batch = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(install_batch)


class InstallBatchTests(unittest.TestCase):
    def test_install_check_drift_and_force(self):
        with TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "project"
            workspace.mkdir()

            updated = install_batch.install_plugin(workspace, copy_example=True)
            self.assertEqual(len(updated), len(install_batch.MANAGED_FILES))
            self.assertTrue((workspace / "rules.md").is_file())

            plugin_dir = workspace / ".cline/plugins/qa-pattern"
            self.assertFalse((plugin_dir / "desktop").exists())
            self.assertTrue((plugin_dir / "skills/qa-pattern/SKILL.md").is_file())
            self.assertEqual(install_batch.install_plugin(workspace, check=True), [])

            # Re-running without changes is idempotent.
            self.assertEqual(install_batch.install_plugin(workspace), [])

            # Local edit is detected by --check and preserved without --force.
            target = plugin_dir / "index.ts"
            target.write_text("// local edit\n", encoding="utf-8")
            self.assertEqual(install_batch.install_plugin(workspace, check=True), ["index.ts"])
            with self.assertRaises(SystemExit):
                install_batch.install_plugin(workspace)

            # --force restores repository contents.
            restored = install_batch.install_plugin(workspace, force=True)
            self.assertEqual(restored, ["index.ts"])
            self.assertEqual(install_batch.install_plugin(workspace, check=True), [])

            # Installed copy runs completely standalone in isolated mode.
            out_dir = Path(tmp) / "artifacts"
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(plugin_dir / "engine/batch.py")],
                cwd=workspace,
                env={"QA_OUTPUT_DIR": str(out_dir)},
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "GENERATED")
            self.assertEqual(payload["compiled"], 3)

            verify_proc = subprocess.run(
                [sys.executable, "-I", "-B", str(plugin_dir / "engine/batch.py"), "--verify", str(out_dir / payload["job"])],
                cwd=workspace,
                env={},
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(verify_proc.stdout)["status"], "VERIFIED")

    def test_refuses_symlinks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "project"
            workspace.mkdir()
            outside = root / "outside"
            outside.mkdir()
            (workspace / ".cline").symlink_to(outside)
            with self.assertRaises(SystemExit):
                install_batch.install_plugin(workspace)

    def test_write_runtime_config_and_global_dir_helper(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugin_dir = root / "Documents/Cline/Plugins/qa-pattern"
            updated = install_batch.install_to_dir(plugin_dir)
            self.assertEqual(len(updated), len(install_batch.MANAGED_FILES))
            self.assertEqual(install_batch.install_to_dir(plugin_dir, check=True), [])

            cfg_path = root / "Documents/Cline/qa-pattern.json"
            out_dir = root / "Documents/Cline/QA-Pattern-Output"
            install_batch.write_runtime_config(cfg_path, Path(sys.executable), out_dir)
            cfg = json.loads(cfg_path.read_text("utf-8"))
            self.assertEqual(cfg, {"python": sys.executable, "outputDir": str(out_dir)})
            self.assertTrue(out_dir.is_dir())


if __name__ == "__main__":
    unittest.main()
