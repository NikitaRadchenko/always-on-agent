#!/usr/bin/env python3
"""Autonomous Incident Investigator (read-only; stdlib only).

Commands:
  init           mark all current incidents as seen (no issues created)
  cycle          detect new incidents, investigate with Claude, file GitHub issues
  status         show local state
  forget ID      drop an incident from local state (demo reset)

Safety: Claude is run with NO tools (pure text in / JSON out). The only
side effects are writing .agent-state/ and `gh issue create` in the fork.
"""
import fcntl, glob, json, os, re, subprocess, sys, time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(ROOT, ".agent-state")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
MAX_ATTEMPTS = 5          # then marked "failed" and left for a human
MAX_PER_CYCLE = 3
BACKOFF_BASE = 30         # seconds; doubles per failed attempt
GH_RETRIES = 3

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def log(*a): print(f"[{datetime.now().strftime('%H:%M:%S')}]", *a, flush=True)

# ---------- state ----------
def load_state():
    try:
        with open(STATE_FILE) as f: return json.load(f)
    except FileNotFoundError: return {"incidents": {}}
    except json.JSONDecodeError:
        log("WARN: state file corrupt; starting empty (GitHub check still prevents duplicates)")
        return {"incidents": {}}

def save_state(st):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f: json.dump(st, f, indent=2, sort_keys=True)
    os.replace(tmp, STATE_FILE)   # atomic

def incidents():
    out = {}
    for p in glob.glob(os.path.join(ROOT, "issues", "*.json")):
        with open(p) as f: d = json.load(f)
        out[d["id"]] = d
    return out

# ---------- github ----------
WRITE_VERBS = {"create", "comment", "close", "edit", "delete", "reopen", "transfer", "pin"}

def gh(*args, retries=GH_RETRIES):
    if len(args) > 1 and args[1] in WRITE_VERBS:
        if "-R" not in args or args[args.index("-R") + 1] != APPROVED_REPO:
            raise RuntimeError(f"blocked gh write without -R {APPROVED_REPO}: {args[:3]}")
    last = ""
    for i in range(retries):
        r = subprocess.run(["gh", *args], capture_output=True, text=True, cwd=ROOT)
        if r.returncode == 0: return r.stdout.strip()
        last = (r.stderr or r.stdout).strip()
        time.sleep(2 ** i)
    raise RuntimeError(f"gh {' '.join(args[:2])} failed: {last}")

APPROVED_REPO = "NikitaRadchenko/always-on-agent"   # the ONLY repo we may write to

def repo():
    """Hard allowlist. Never derived from gh defaults (which resolve forks to upstream).
    `origin` must point at the approved repo or we refuse to run."""
    url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True,
                         text=True, cwd=ROOT).stdout.strip()
    if not re.search(rf"github\.com[:/]{re.escape(APPROVED_REPO)}(\.git)?$", url, re.I):
        raise RuntimeError(f"origin ({url!r}) is not the approved repo {APPROVED_REPO}; refusing")
    return APPROVED_REPO

def existing_issue_url(repo_name, inc_id):
    """Source of truth against duplicates: look for [ID] in titles of ALL issues."""
    out = gh("issue", "list", "-R", repo_name, "--state", "all", "--limit", "500",
             "--json", "title,url")
    for it in json.loads(out or "[]"):
        if f"[{inc_id}]" in it["title"]: return it["url"]
    return None

# ---------- investigation ----------
PROMPT = """You are an incident investigator. Analyse the incident below using ONLY the
runbooks and deploy history provided. You have no tools; do not claim to have run any
checks. Be calibrated: separate what the data shows from what you infer, and list what
is unknown. Do not recommend anything that was not supported by a runbook or evidence
without labelling it as a hypothesis. Never state that an action was taken.

Use each runbook's severity guide if it has one; otherwise reason from impact
(P0 all customers/outage, P1 one tenant or major degradation, P2 partial/minor,
P3 single user or non-urgent). If the item is not actually an incident (e.g. a feature
request), say so and use P3.

Reply with ONLY one JSON object, no markdown fences, with these keys:
  "severity": "P0"|"P1"|"P2"|"P3",
  "severity_rationale": string,
  "summary": string (1-2 sentences),
  "likely_root_cause": string,
  "confidence": "low"|"medium"|"high",
  "evidence": [string, ...]            (cite files/fields, e.g. deploys/recent.json payment-service v4.8.2),
  "uncertainty": [string, ...]         (what is unconfirmed, alternative explanations),
  "recommended_actions": [string, ...] (ordered; mark any that are hypotheses),
  "runbooks_used": [string, ...]
"""

def build_context(inc):
    parts = [PROMPT, "\n=== INCIDENT ===\n", json.dumps(inc, indent=2)]
    parts.append("\n=== DEPLOY HISTORY (deploys/recent.json) ===\n")
    parts.append(open(os.path.join(ROOT, "deploys", "recent.json")).read())
    for p in sorted(glob.glob(os.path.join(ROOT, "runbooks", "*.md"))):
        parts.append(f"\n=== RUNBOOK runbooks/{os.path.basename(p)} ===\n" + open(p).read())
    return "".join(parts)

REQUIRED = ["severity", "summary", "likely_root_cause", "confidence",
            "evidence", "uncertainty", "recommended_actions"]

MCP_PROMPT = """You are an incident investigator with READ-ONLY monitoring tools (MCP server "monitor"):
list_incidents, get_incident, query_logs, query_metrics, get_alerts, get_deployments, list_runbooks, get_runbook.
Investigate incident {iid} yourself: DECIDE which tools to call and in what order, follow the evidence,
and test competing hypotheses (e.g. compare metric baselines, check what changed just before onset, look at
neighbouring services). Use at most ~12 tool calls. You may NOT claim to have taken any action.
Be calibrated: separate what the data shows from what you infer; list what is unknown and what you could not check.
Cite concrete evidence (service, timestamp, log line, metric value, deploy version/commit).
Severity: BEFORE assigning it, find the severity guide among the runbooks (list_runbooks) and read it with get_runbook.
Apply its criteria to the numbers you actually measured (error rate, latency vs. baseline, alerts, customer scope) and
quote both the criteria and the measured values in "severity_rationale". Do not infer severity from how alarming the cause sounds.

Reply, when finished, with ONLY one JSON object, no markdown fences, with keys:
  "severity", "severity_rationale", "summary", "likely_root_cause" (name the specific change and mechanism if evidenced),
  "confidence" ("low"|"medium"|"high"), "evidence" [strings], "uncertainty" [strings],
  "recommended_actions" [strings; mark hypotheses], "runbooks_used" [strings]
"""

def investigate_mcp(inc):
    cfg = os.path.join(STATE_DIR, "mcp.json")
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(cfg, "w") as f:
        json.dump({"mcpServers": {"monitor": {"command": sys.executable,
                   "args": [os.path.join(ROOT, "monitor_mcp", "server.py")]}}}, f)
    r = subprocess.run(["claude", "-p", "--mcp-config", cfg, "--strict-mcp-config", "--tools", "",
                        "--allowedTools", "mcp__monitor__*", "--output-format", "stream-json", "--verbose",
                        "--no-session-persistence", "--disable-slash-commands"],
                       input=MCP_PROMPT.format(iid=inc["id"]), capture_output=True, text=True, timeout=420, cwd="/tmp")
    trace, final = [], None
    for line in r.stdout.splitlines():
        try: ev = json.loads(line)
        except json.JSONDecodeError: continue
        if ev.get("type") == "assistant":
            for c in ev.get("message", {}).get("content", []):
                if c.get("type") == "tool_use":
                    trace.append({"tool": c["name"].replace("mcp__monitor__", ""), "args": c.get("input", {})})
        elif ev.get("type") == "result": final = ev.get("result")
    if r.returncode != 0 or final is None:
        raise RuntimeError(f"claude exit {r.returncode}: {(r.stderr or r.stdout)[-300:].strip()}")
    return parse_report(final), trace

def parse_report(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m: raise RuntimeError("no JSON in model output")
    rep = json.loads(m.group(0))
    missing = [k for k in REQUIRED if k not in rep]
    if missing: raise RuntimeError(f"report missing keys {missing}")
    if rep["severity"] not in ("P0", "P1", "P2", "P3"): raise RuntimeError("bad severity")
    return rep

def investigate(inc):
    if os.environ.get("INVESTIGATOR_MODE", "mcp") == "mcp": return investigate_mcp(inc)
    return investigate_static(inc), []

def investigate_static(inc):
    r = subprocess.run(
        ["claude", "-p", "--tools", "", "--no-session-persistence", "--disable-slash-commands"],
        input=build_context(inc), capture_output=True, text=True, timeout=240, cwd="/tmp")
    if r.returncode != 0: raise RuntimeError(f"claude exit {r.returncode}: {r.stderr.strip()[:300]}")
    return parse_report(r.stdout)

def bullets(xs): return "\n".join(f"- {x}" for x in xs) or "- (none)"

def render(inc, rep):
    return f"""<!-- incident-id: {inc['id']} -->
**Incident:** `{inc['id']}`  |  **Severity:** **{rep['severity']}**  |  **Confidence:** {rep['confidence']}
**Opened:** {inc['opened_at']}  |  **Reporter:** {inc['reporter']}  |  **Source:** `issues/{inc['id']}.json`

## Summary
{rep['summary']}

## Severity rationale
{rep.get('severity_rationale', '_not provided_')}

## Likely root cause
{rep['likely_root_cause']}

## Evidence
{bullets(rep['evidence'])}

## Uncertainty / what is NOT confirmed
{bullets(rep['uncertainty'])}

## Recommended actions (for a human to approve)
{bullets(rep['recommended_actions'])}

---
_Runbooks consulted: {', '.join(rep.get('runbooks_used', [])) or 'none'}. Generated by the Always-On Incident Investigator at {now()}. Read-only: no production system, deploy, or PR was touched._
"""

def save_report(iid, inc, rep, trace, started, dur, url):
    """Investigator output for the independent Evaluator. Contains NO ground truth."""
    d = os.path.join(STATE_DIR, "reports"); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, f"{iid}.json"), "w") as f:
        json.dump({"incident_id": iid, "started_at": started, "finished_at": now(), "duration_s": dur,
                   "issue_url": url, "report": rep, "tool_trace": trace}, f, indent=2)

# ---------- commands ----------
def cmd_init():
    st = load_state()
    n = 0
    for iid in incidents():
        if iid not in st["incidents"]:
            st["incidents"][iid] = {"status": "baseline", "updated": now()}; n += 1
    save_state(st)
    log(f"init: {n} incident(s) marked as already seen; {len(st['incidents'])} total. No issues created.")

def cmd_status():
    for iid, s in sorted(load_state()["incidents"].items()):
        print(iid, s.get("status"), s.get("issue_url", ""), s.get("last_error", ""))

def cmd_forget(iid):
    st = load_state(); st["incidents"].pop(iid, None); save_state(st); log(f"forgot {iid}")

def cmd_cycle():
    os.makedirs(STATE_DIR, exist_ok=True)
    lock = open(os.path.join(STATE_DIR, "lock"), "w")
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: log("another cycle is still running; skipping"); return 0

    st = load_state(); incs = incidents()
    todo = []
    for iid, inc in incs.items():
        s = st["incidents"].get(iid)
        if s is None: todo.append(inc)
        elif s["status"] == "retry" and s.get("next_attempt_at", "") <= now(): todo.append(inc)
    todo.sort(key=lambda i: i["opened_at"])
    stuck = [i for i, s in st["incidents"].items() if s["status"] == "failed"]
    if stuck: log(f"WARN: giving up on {stuck} after {MAX_ATTEMPTS} attempts (needs a human)")
    if not todo: log(f"no new incidents ({len(incs)} known)."); return 0
    log(f"{len(todo)} new incident(s): {[i['id'] for i in todo]}")

    try: repo_name = repo()
    except Exception as e: log(f"ERROR: cannot reach GitHub: {e}"); return 1
    rc = 0
    for inc in todo[:MAX_PER_CYCLE]:
        iid = inc["id"]; s = st["incidents"].get(iid, {"attempts": 0})
        try:
            url = existing_issue_url(repo_name, iid)       # dedupe vs GitHub BEFORE spending tokens
            if url:
                log(f"{iid}: issue already exists on GitHub -> {url} (no duplicate)")
            else:
                log(f"{iid}: investigating ({os.environ.get('INVESTIGATOR_MODE', 'mcp')} mode)...")
                t0 = time.time(); started = now()
                rep, trace = investigate(inc)
                dur = round(time.time() - t0, 1)
                log(f"{iid}: investigation took {dur}s, {len(trace)} tool call(s): {[t['tool'] for t in trace]}")
                log(f"{iid}: severity={rep['severity']} confidence={rep['confidence']}; creating issue")
                title, body = f"[{iid}] [{rep['severity']}] {inc['title']}", render(inc, rep)
                if os.environ.get("INVESTIGATOR_DRY_RUN"):
                    save_report(iid, inc, rep, trace, started, dur, None)
                    log(f"{iid}: DRY RUN - would create issue: {title}  (nothing created, state not updated)")
                    continue
                url = gh("issue", "create", "-R", repo_name, "--title", title, "--body", body,
                         retries=1)  # never blind-retry a create
                save_report(iid, inc, rep, trace, started, dur, url)
                log(f"{iid}: created {url}")
            st["incidents"][iid] = {"status": "issued", "issue_url": url, "updated": now()}
        except Exception as e:
            a = s.get("attempts", 0) + 1; rc = 1
            if a >= MAX_ATTEMPTS:
                st["incidents"][iid] = {"status": "failed", "attempts": a, "last_error": str(e)[:300], "updated": now()}
            else:
                nxt = datetime.fromtimestamp(time.time() + BACKOFF_BASE * 2 ** (a - 1), timezone.utc).isoformat(timespec="seconds")
                st["incidents"][iid] = {"status": "retry", "attempts": a, "next_attempt_at": nxt,
                                        "last_error": str(e)[:300], "updated": now()}
            log(f"{iid}: FAILED attempt {a}/{MAX_ATTEMPTS}: {e}")
        save_state(st)
    return rc

if __name__ == "__main__":
    c = sys.argv[1] if len(sys.argv) > 1 else ""
    if c == "init": cmd_init()
    elif c == "cycle": sys.exit(cmd_cycle())
    elif c == "status": cmd_status()
    elif c == "forget" and len(sys.argv) > 2: cmd_forget(sys.argv[2])
    else: print(__doc__); sys.exit(2)
