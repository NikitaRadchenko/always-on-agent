#!/usr/bin/env bash
# Rehearsal reset: remove the incident file and forget it locally.
# NOTE: dedupe also checks GitHub, so to re-run the same ID you must first
# delete/rename its GitHub issue, or just use a different staged incident.
set -euo pipefail
cd "$(dirname "$0")/.."
ID="${1:-PROD-4531}"
rm -f "issues/$ID.json"
python3 agent/investigator.py forget "$ID"
