#!/usr/bin/env bash
# Live-demo trigger: drops a staged synthetic incident into issues/ (default PROD-4531).
set -euo pipefail
cd "$(dirname "$0")/.."
ID="${1:-PROD-4531}"
cp "demo/$ID.json" "issues/$ID.json"
echo "Activated $ID -> issues/$ID.json"
