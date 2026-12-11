#!/usr/bin/env bash
# AI Simian Army live demo: chaos -> investigate (MCP) -> GitHub issue -> independent evaluation.
# DRY_RUN=1 ./demo/simian_demo.sh   investigates but creates NO GitHub issue.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=$(python3 chaos/simulator.py demo | tee /dev/stderr | grep '^READY:')
ID=$(echo "$OUT" | awk '{print $2}')
echo; echo "=== Investigator cycle ==="
if [ "${DRY_RUN:-}" = "1" ]; then INVESTIGATOR_DRY_RUN=1 ./cycle.sh; else ./cycle.sh; fi
echo; echo "=== Independent evaluation ==="
python3 evaluator/evaluate.py "$ID"
