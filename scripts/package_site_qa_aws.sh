#!/usr/bin/env bash
# Build dist/chat.zip and dist/breaker.zip for the Lambda functions. Files get a fixed date so the same content always
# gives the same zip, and Terraform only updates a function when something really changed.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/build_chunks.py site-qa-aws "$@"
rm -rf dist && mkdir -p dist/chat dist/breaker
cp endpoints/site-qa-aws/{lambda_function,rag}.py endpoints/chat/chat_core.py scripts/{output_guard,scenario}.py dist/chat/
cp agents/site-assistant/instructions.md agents/site-qa-aws/build/{pages,knowledge}.md dist/chat/
python3 - <<'PY'
import json, os, sys
sys.path.insert(0, "scripts")
import build_knowledge, scenario
json.dump(json.load(open("agents/site-qa-aws/agent.json"))["output"]["schema"], open("dist/chat/schema.json", "w"))
json.dump(scenario.names_from_site(build_knowledge.SITE_ROOT), open("dist/chat/names.json", "w"))
PY
cp endpoints/site-qa-aws/breaker.py dist/breaker/
for d in chat breaker; do
  find "dist/$d" -exec touch -t 202601010000 {} +
  (cd "dist/$d" && find . -type f | LC_ALL=C sort | zip -qX "../$d.zip" -@)
done
ls -l dist/*.zip
