#!/usr/bin/env bash
# Safe pre-recording reset. NOTHING is deleted and NOTHING is created on GitHub:
#  - live telemetry is moved to telemetry/archive/ (history kept) so the next scenario starts clean
#  - existing incidents are marked "seen" locally so only the NEW incident is investigated
# Existing GitHub issues, reports, private ground truth and evaluations are untouched.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -s telemetry/events.jsonl ]; then
  mkdir -p telemetry/archive
  mv telemetry/events.jsonl "telemetry/archive/events-$(date -u +%Y%m%dT%H%M%SZ).jsonl"
  echo "telemetry archived -> telemetry/archive/"
else echo "telemetry already empty"; fi
python3 agent/investigator.py init
python3 demo/isolation_check.py
