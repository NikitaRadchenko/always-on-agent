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

# Always-On Incident Investigator (hackathon demo)

Detects new `issues/*.json` incidents, investigates them against `runbooks/` and
`deploys/recent.json` (Claude, no tools), and files a GitHub Issue with severity,
root cause, evidence, **uncertainty** and recommended actions. Read-only: it never
touches production, deploys or PRs.

Writes are hard-restricted to `NikitaRadchenko/always-on-agent` (`APPROVED_REPO` in
`agent/investigator.py`); it refuses to run if `origin` differs. State: `.agent-state/` (git-ignored).

```bash
# 0. One-time: mark existing incidents as seen (creates NO issues)
python3 agent/investigator.py init

# 1. One investigation cycle (idempotent; this is what /loop runs)
./cycle.sh

# 2. LIVE DEMO: trigger the new incident, then run the cycle
demo/activate.sh            # stages PROD-4531
./cycle.sh                  # investigates + creates the GitHub issue
./cycle.sh                  # second run: "no new incidents" -> no duplicate

# 3. Inspect / reset
python3 agent/investigator.py status
demo/reset.sh               # remove incident + forget locally (GitHub issue stays)

# 4. Scheduling (do manually in Claude Code, not started by default)
#    /loop 1m run ./cycle.sh and report its one-line outcome
```

Duplicate protection: local state **and** a GitHub scan for `[PROD-xxxx]` in all issue
titles (open + closed) before any investigation. Failures retry with backoff
(30s, 60s, ... up to 5 attempts, then `failed` for a human). `PROD-4530` was used for rehearsal.
