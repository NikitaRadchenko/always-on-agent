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
