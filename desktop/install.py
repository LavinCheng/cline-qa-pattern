"""Apply the Desktop integration to a compatible local Cline checkout."""
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
checkout = Path(sys.argv[1]).resolve()
app = checkout / "apps/examples/desktop-app"
view = app / "webview/components/views/qa-pattern"
if not (app / "sidecar/commands.ts").exists():
    raise SystemExit("Expected the Cline checkout root")
files = {view / p.name: p.read_bytes() for p in (here / "view").glob("*") if p.is_file()}
files[app / "sidecar/qa-pattern.ts"] = (here / "qa-pattern.ts").read_bytes()
for path, data in files.items():
    if path.exists() and path.read_bytes() != data:
        raise SystemExit(f"Preserve local changes before installing: {path}")
def patch(*args):
    return subprocess.run(["git", "apply", *args, str(here / "host.patch")], cwd=checkout,
                          capture_output=True, text=True)
if patch("--reverse", "--check").returncode:
    check = patch("--check")
    if check.returncode:
        raise SystemExit(check.stderr)
    patch().check_returncode()
for path, data in files.items():
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
print("Installed QA Pattern Desktop source. Rebuild webview, sidecar and app.")
