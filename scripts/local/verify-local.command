#!/bin/zsh
set -eu
qa_dir="${0:A:h}"
cd "$qa_dir/../cline-qa-pattern"
export CLINE_DIR="$qa_dir/state" CLINE_DATA_DIR="$qa_dir/state/data"
export CLINE_TELEMETRY_DISABLED=1 CLINE_NO_AUTO_UPDATE=1
export QA_PYTHON="$qa_dir/venv/bin/python" QA_OUTPUT_DIR="$qa_dir/artifacts"
export PATH="$qa_dir/bin:$PATH"
"$QA_PYTHON" -B -m unittest discover -s tests -v
../cline/node_modules/.bin/tsc --noEmit --moduleResolution bundler --module esnext --target es2022 --strict --allowImportingTsExtensions --skipLibCheck --typeRoots ../cline/node_modules/@types --types node index.ts
bun tests/worker.mjs
for item in index.ts qa-pattern.ts package.json fixtures/rules.json engine/demo.py; do
  cmp "$item" "$qa_dir/demo/.cline/plugins/qa-pattern/$item"
done
CLINE_SESSION_BACKEND_MODE=local CLINE_TRUST_WORKSPACE=1 "$qa_dir/run-cli.command" config tools --json > "$qa_dir/logs/native-cli-tools.json"
"$QA_PYTHON" -c 'import json,sys; tools={t.get("name") for t in json.load(open(sys.argv[1])) if t.get("pluginName")=="qa-pattern" and t.get("enabled")}; assert tools=={"qa_pattern_generate","qa_pattern_compare","qa_drc_demo"},tools;print("CLI tools",sorted(tools))' "$qa_dir/logs/native-cli-tools.json"
echo 'Local QA checks passed.'
