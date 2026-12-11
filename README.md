# Project AI Simian Army — Autonomous Chaos & Incident Investigation.

# Synthetic Enterprise Repo

This is the working environment for the Always-On Ops Agent. Fork or clone this into a GitHub repo on your own account, then point your routine at it.



## What's in here

- `issues/` — Open production incidents (JSON). Realistic but synthetic.
- `runbooks/` — Operational playbooks the agent can reference.
- `deploys/` — Recent deploy log (`recent.json`), used for correlating incidents with deploys.
- `contracts/` — Vendor contracts (for Card C — Compliance Drift).
- `compliance-policy.md` — The policy the compliance agent enforces.

All data is fictional. Companies, names, error messages, contract terms — none of it maps to real systems.

## How to use

```bash
# Clone (or fork) this into your own GitHub
gh repo create my-hackathon-repo --private --clone
cd my-hackathon-repo
cp -r ../partner-basecamp-hackathon/01-always-on-ops-agent/synthetic-repo/* .
git add . && git commit -m "Seed synthetic enterprise data" && git push

# Then point your routine at this repo via the Routines UI
```

---

# Always-On Incident Investigator

Detects new `issues/*.json` incidents, investigates them against `runbooks/` and
`deploys/recent.json` using `claude -p` with **no tools** (verified to work when launched
from inside Claude Code, no nested-session error), and files a GitHub Issue with severity,
root cause, evidence, uncertainty and recommended actions. Read-only: no production, deploy or PR changes.

**Safety:** every `gh` write is hard-restricted to `NikitaRadchenko/always-on-agent`
(`APPROVED_REPO` in `agent/investigator.py`), always passed as `-R`; the agent refuses to run if
`origin` differs and never uses `upstream` (`rosscrooke/...`).

**Dedupe:** `.agent-state/state.json` (git-ignored) plus a GitHub scan for `[PROD-xxxx]` in all
issue titles (open and closed) before any investigation. Failures retry with backoff, then `failed`.

## Demo commands

```bash
python3 agent/investigator.py init   # one-time: mark existing incidents as seen (no issues)
demo/activate.sh PROD-4531           # stage a new incident (copies demo/PROD-4531.json into issues/)
./cycle.sh                           # one cycle: investigates and creates the GitHub issue
./cycle.sh                           # again: "no new incidents" -> no duplicate
python3 agent/investigator.py status # show local state
gh issue list -R NikitaRadchenko/always-on-agent --state all
```

Reset a demo incident: `demo/reset.sh PROD-4531`, and also delete or rename its GitHub issue,
because dedupe checks GitHub too. Scheduling (not started by default): `/loop 1m ./cycle.sh`.

---

# AI Simian Army (chaos → investigate → evaluate)

```
chaos/simulator.py ──writes──► telemetry/events.jsonl (append-only logs/metrics/alerts/deploys) + issues/PROD-6xxx.json (customer ticket)
        │                                   ▲ read-only
        └─ ground truth ► ~/.simian-army-private/ (PRIVATE)       monitor_mcp/server.py (MCP, 8 read-only tools)
                                  │                                        ▲ the Investigator chooses which tools to call
                                  ▼                                        │
                    evaluator/evaluate.py ◄── .agent-state/reports ── agent/investigator.py ──► GitHub issue (fork only)
```

- **Independence:** the Investigator only sees what the MCP server exposes (issues, telemetry, deploys, runbooks).
  Ground truth lives outside the repo (`SIMIAN_PRIVATE_DIR`, default `~/.simian-army-private`); neither the MCP server nor
  the Investigator ever reads it. The Evaluator is the only reader, and it never feeds anything back.
- **Simulator:** Haiku designs the scenario and each phase of telemetry; Python picks the fault archetype/severity, validates
  every event (type, service, time window), emits the trigger deploy itself (causal anchor) and appends events.
- **Evaluator:** root-cause verdict (Haiku judge vs. truth), severity exact/off-by-N, time to diagnose, tool calls.

```bash
# One command, full demo (~2 min, creates NO GitHub issue):
DRY_RUN=1 ./demo/simian_demo.sh
# Same, but files the real GitHub issue in the fork:
./demo/simian_demo.sh

# Or step by step:
python3 chaos/simulator.py demo                 # generate one incident (~75s); prints READY: PROD-6xxx
INVESTIGATOR_DRY_RUN=1 ./cycle.sh               # investigate via MCP, print what would be filed
./cycle.sh                                      # investigate and create the GitHub issue (deduped)
python3 evaluator/evaluate.py PROD-6xxx         # compare with private ground truth
python3 chaos/simulator.py new|step ID|status   # finer control
python3 chaos/simulator.py run --interval 300 --max 3   # NOT started by default: one scenario per interval
INVESTIGATOR_MODE=static ./cycle.sh             # legacy mode (no MCP; runbooks/deploys pasted into the prompt)
```

---

## Recording workflow (2–3 min video)

```bash
# 0. RESET (safe: archives telemetry, marks old incidents seen, runs the isolation check; deletes nothing, creates no issues)
./demo/reset_demo.sh

# 1. LOOP — type in Claude Code (start this first; the Investigator then runs autonomously every minute):
#    /loop 1m cd <repo> && INVESTIGATOR_MODE=mcp ./cycle.sh   (report new incidents, MCP tools called, issue URL)

# 2. CHAOS — second terminal (~70s; the ticket appears only in the last phase). Severity is optional: P1|P2|P3
python3 chaos/simulator.py demo --severity P2

# 3. OBSERVE
python3 agent/investigator.py status
gh issue list -R NikitaRadchenko/always-on-agent --state all

# 4. EVALUATION — only after the issue exists (reads private ground truth; honest scores, nothing is tuned)
python3 evaluator/evaluate.py --latest

# 5. STOP — in Claude Code: CronDelete <job-id> (CronList shows it), then CronList must say "No scheduled jobs"
```

Severity is defined in `runbooks/severity-guide.md` (measured error rate / latency multiple / alert level / customer scope).
The simulator drives telemetry to the scenario's intended impact profile; the Investigator reads the same guide through MCP.
Each new scenario archives the previous live telemetry (`telemetry/archive/`), so investigations never see old scenarios.
