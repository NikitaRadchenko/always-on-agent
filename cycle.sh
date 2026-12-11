#!/usr/bin/env bash
# One investigation cycle. Safe to run repeatedly (idempotent).
exec python3 "$(dirname "$0")/agent/investigator.py" cycle
