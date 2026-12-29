#!/bin/zsh
set -eu
qa_dir="${0:A:h}"
cd "$qa_dir/demo"
if [[ -x "$HOME/.local/node/bin/codex" ]]; then export PATH="$HOME/.local/node/bin:$PATH"; fi
export CLINE_DIR="$qa_dir/state" CLINE_DATA_DIR="$qa_dir/state/data"
export CLINE_HUB_DISCOVERY_PATH="$qa_dir/state/discovery.json"
export CLINE_NO_AUTO_UPDATE=1 CLINE_TELEMETRY_DISABLED=1
export QA_PYTHON="$qa_dir/venv/bin/python" QA_OUTPUT_DIR="$qa_dir/artifacts"
exec "$qa_dir/../cline/apps/examples/desktop-app/src-tauri/target/debug/bundle/macos/Cline Dev.app/Contents/MacOS/cline-app" >> "$qa_dir/logs/desktop-native.log" 2>&1
