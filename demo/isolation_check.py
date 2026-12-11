#!/usr/bin/env python3
"""Verifies the Investigator-side surface exposes no private ground truth. Read-only; no LLM calls.
Checks: (1) code has no reference to the private dir, (2) path traversal via MCP tools is refused,
(3) no 8-word run of any scenario's secret root cause appears in anything MCP can return,
(4) the Investigator's claude process has built-in tools disabled and only the monitor MCP server."""
import glob, itertools, json, os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE = os.environ.get("SIMIAN_PRIVATE_DIR", os.path.expanduser("~/.simian-army-private"))
sys.path.insert(0, os.path.join(ROOT, "monitor_mcp")); import server
ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)

src = open(os.path.join(ROOT, "monitor_mcp", "server.py")).read() + open(os.path.join(ROOT, "agent", "investigator.py")).read()
check("investigator + MCP server never reference the private dir", "simian-army-private" not in src and "SIMIAN_PRIVATE_DIR" not in src)
check("investigator runs claude with --tools '' and --strict-mcp-config", '"--tools", ""' in src and "--strict-mcp-config" in src and 'mcp__monitor__*' in src)
tr = [server.t_get_incident({"id": "../../.simian-army-private/scenarios/PROD-6002"}), server.t_get_runbook({"name": "../../.simian-army-private/scenarios/PROD-6002.json"}),
      server.t_get_runbook({"name": "/etc/passwd"})]
check("path traversal cannot reach private files (no ground-truth fields; runbook traversal refused)",
      not any(k in json.dumps(tr[0]) for k in ("root_cause", "expected_severity", "causal_chain")) and all("error" in t for t in tr[1:]))
blob = " ".join(json.dumps(f(a)) for f, _, _ in server.TOOLS.values() for a in [{}, {"limit": 60}])
for p in glob.glob(os.path.join(ROOT, "issues", "*.json")): blob += open(p).read()
blob = re.sub(r"\W+", " ", blob.lower())
leaks = []
for p in glob.glob(os.path.join(PRIVATE, "scenarios", "*.json")):
    t = json.load(open(p)); words = re.sub(r"\W+", " ", t["root_cause"].lower()).split()
    if any(" ".join(words[i:i + 8]) in blob for i in range(max(1, len(words) - 7))): leaks.append(t["incident_id"])
check(f"no 8-word run of any secret root cause is exposed via MCP/issues ({len(glob.glob(os.path.join(PRIVATE,'scenarios','*.json')))} scenarios checked)", not leaks)
sys.exit(0 if ok else 1)
