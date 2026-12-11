#!/usr/bin/env python3
"""Chaos Simulator (LLM-driven by Claude Haiku; Python owns scheduling/persistence/validation).

Writes ONLY observable data: telemetry/events.jsonl (append-only logs/metrics/alerts/deploys)
and a customer-style ticket in issues/. The true root cause + expected severity go to a PRIVATE
dir (default ~/.simian-army-private) that the Investigator and the MCP server never read.

Commands:
  new [--archetype A] [--severity P1]   create a scenario (private plan), no telemetry yet
  step [ID]                              emit the next phase of telemetry (3 phases; last files the ticket)
  demo [--delay S]                       new + all steps: one complete incident, ready for ./cycle.sh
  run --interval S --max N               (NOT started by default) one new scenario every S seconds
  status                                 list scenarios (progress only, no ground truth)
"""
import argparse, fcntl, json, os, random, shutil, sys, time
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
from llm import ask_json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE = os.environ.get("SIMIAN_PRIVATE_DIR", os.path.expanduser("~/.simian-army-private"))
SCEN_DIR = os.path.join(PRIVATE, "scenarios")
EVENTS = os.path.join(ROOT, "telemetry", "events.jsonl")
MODEL = os.environ.get("CHAOS_MODEL", "haiku")
SERVICES = ["api-gateway", "auth-service", "checkout-service", "inventory-service",
            "notification-service", "search-service", "orders-db", "session-cache"]
ARCHETYPES = {
    "bad_config_deploy": ("a deploy shipped a config change that shrank a resource limit (e.g. DB connection pool, thread pool)", "checkout-service"),
    "memory_leak": ("a deploy introduced a memory leak; instances are progressively OOM-killed and restarted", "search-service"),
    "dependency_timeout": ("a deploy lowered a client timeout / removed a retry budget toward a dependency, causing cascading failures", "notification-service"),
    "cache_eviction": ("a config change reduced cache memory / changed the eviction policy, causing key evictions and extra DB load", "session-cache"),
    "bad_migration": ("a schema migration dropped or failed to create an index, so queries became slow", "orders-db"),
}
SEV_GUIDE = {"P0": "total outage for all customers", "P1": "major degradation affecting most customers or a core function",
             "P2": "partial/minor degradation for a subset of users", "P3": "minor, low-impact issue"}
# Observable impact each severity must produce (mirrors runbooks/severity-guide.md, which the Investigator reads via MCP).
IMPACT = {
    "P1": dict(max_err_pct=50, text="CORE customer function (checkout/login/search/orders) failing for MOST customers: peak error rate 15-40%, p99 latency 5-10x baseline, 2-3 page-level alerts firing. The ticket should describe a widespread failure."),
    "P2": dict(max_err_pct=10, text="noticeable degradation for a SUBSET of customers, retry often works: peak error rate 2-8%, p99 latency 2-3x baseline, at most ONE warning-level alert. The ticket should describe intermittent trouble for some users."),
    "P3": dict(max_err_pct=1.0, text="minor impact, few customers notice, delays but nothing lost: peak error rate 0.2-0.8%, p99 latency under 1.5x baseline, NO page-level alert (at most one low-urgency warning), non-core/background function. The ticket should describe an occasional minor annoyance by a few users."),
}
PHASES = [  # (name, window start/end in minutes before 'now', description)
    ("baseline+trigger", (-75, -45), "Healthy baseline operation; the triggering change is deployed at the very end of this window (Python emits the deploy event itself). Include normal INFO logs and steady metrics for several services."),
    ("degradation", (-45, -20), "Subtle early symptoms only: WARN logs, slowly drifting metrics on the fault service and its direct neighbours. No customer-visible outage yet. Still include unrelated noise from other services."),
    ("impact", (-20, 0), "Customer impact at its PEAK for this scenario's impact profile (see profile; do not exceed it): matching logs, metrics, alerts, plus the customer/support ticket."),
]
TYPES = {"log", "metric", "alert", "deploy"}

def now(): return datetime.now(timezone.utc)
def iso(dt): return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
def log(*a): print(f"[chaos {datetime.now().strftime('%H:%M:%S')}]", *a, flush=True)

def path(sid): return os.path.join(SCEN_DIR, f"{sid}.json")
def load(sid):
    with open(path(sid)) as f: return json.load(f)
def save(sc):
    os.makedirs(SCEN_DIR, mode=0o700, exist_ok=True)
    tmp = path(sc["incident_id"]) + ".tmp"
    with open(tmp, "w") as f: json.dump(sc, f, indent=2)
    os.replace(tmp, path(sc["incident_id"]))

def next_incident_id():
    used = {int(n[5:9]) for d in (SCEN_DIR, os.path.join(ROOT, "issues")) if os.path.isdir(d)
            for n in os.listdir(d) if n.startswith("PROD-") and n[5:9].isdigit()}
    return f"PROD-{max([6000] + [u + 1 for u in used if u >= 6000])}"

def archive_telemetry():
    """Preserve history, isolate scenarios: move the live store to telemetry/archive/ (never deleted)."""
    if os.path.exists(EVENTS) and os.path.getsize(EVENTS) > 0:
        d = os.path.join(os.path.dirname(EVENTS), "archive"); os.makedirs(d, exist_ok=True)
        dst = os.path.join(d, f"events-{now().strftime('%Y%m%dT%H%M%SZ')}.jsonl")
        shutil.move(EVENTS, dst); log(f"previous telemetry archived -> {os.path.relpath(dst, ROOT)}")

def err_pct_violations(evs, cap):
    bad = []
    for e in evs:
        if e["type"] == "metric" and any(k in e["name"].lower() for k in ("error", "5xx", "fail")):
            u = str(e.get("unit", "")).lower(); v = e["value"]
            pct = v if ("percent" in u or "%" in u) else (v * 100 if u in ("ratio", "fraction") else None)
            if pct is not None and pct > cap * 1.5: bad.append((e["name"], v, u))
    return bad

def append_events(evs):
    os.makedirs(os.path.dirname(EVENTS), exist_ok=True)
    with open(EVENTS, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        for e in evs: f.write(json.dumps(e, sort_keys=True) + "\n")

# ---------- scenario creation ----------
def cmd_new(archetype=None, severity=None):
    rnd = random.Random()
    archetype = archetype or rnd.choice(list(ARCHETYPES))
    severity = severity or rnd.choice(["P1", "P2", "P3"])
    archive_telemetry()   # isolation: every scenario starts with an empty live telemetry store
    desc, svc = ARCHETYPES[archetype]
    plan = ask_json(f"""You design a REALISTIC synthetic production incident for a chaos exercise.
Fault archetype: {desc}. Fault service: {svc}. Target severity: {severity}. Required observable impact profile: {IMPACT[severity]['text']}
Services in the platform: {SERVICES}. Reply with ONLY one JSON object with keys:
 "root_cause": one precise sentence naming the exact change and mechanism,
 "causal_chain": [3-5 short strings, cause -> effect, in order],
 "trigger": {{"service": str, "version": "vX.Y.Z", "commit": 7-hex, "summary": "what the engineer would write in a deploy note (do NOT hint at the failure)", "files_changed": [str]}},
 "affected_services": [services degraded, including "{svc}"],
 "metrics": [{{"service": str, "name": str, "unit": str, "baseline": number, "degraded": number}} (4-6 entries; baseline=healthy value, degraded=value at peak of the incident; error-rate metrics MUST use unit "percent" and respect the impact profile),
 "customer_symptom": "what customers experience, in plain words (no internals)".""", MODEL)
    for k in ("root_cause", "causal_chain", "trigger", "affected_services", "metrics", "customer_symptom"):
        if k not in plan: raise RuntimeError(f"plan missing {k}")
    sid = next_incident_id()
    sc = {"incident_id": sid, "archetype": archetype, "fault_service": svc,
          "expected_severity": severity, "root_cause": plan["root_cause"], "plan": plan,
          "impact_profile": IMPACT[severity]["text"], "phase": 0, "emitted_tail": [], "created_at": iso(now()), "anchor": iso(now())}
    save(sc)
    log(f"scenario {sid} created (ground truth stored privately; not displayed)")
    return sid

# ---------- stepping ----------
def clean_events(raw, lo, hi, known):
    out = []
    for e in raw:
        try:
            ts = datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if e.get("type") not in TYPES or e.get("service") not in known or not (lo <= ts <= hi): continue
            if e["type"] == "metric": e["value"] = float(e["value"]); e["name"] = str(e["name"])
            if e["type"] in ("log", "alert") and not e.get("message"): continue
            out.append(e)
        except (KeyError, ValueError, TypeError): continue
    return sorted(out, key=lambda e: e["ts"])

def cmd_step(sid):
    sc = load(sid); ph = sc["phase"]
    if ph >= len(PHASES): log(f"{sid}: all phases already emitted"); return False
    name, (a, b), desc = PHASES[ph]
    anchor = datetime.strptime(sc["anchor"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    lo, hi = anchor + timedelta(minutes=a), anchor + timedelta(minutes=b)
    plan = sc["plan"]; known = set(SERVICES) | set(plan["affected_services"]) | {plan["trigger"]["service"]}
    last_phase = ph == len(PHASES) - 1
    prompt = f"""You generate REALISTIC production telemetry for a simulated incident (observable data only).
SECRET scenario (never state it, quote it, or hint at it in any message): {json.dumps({k: plan[k] for k in ('root_cause','causal_chain','trigger','affected_services','metrics')})}
Phase {ph+1}/{len(PHASES)} "{name}": {desc}
Impact profile for this incident (observable telemetry MUST stay consistent with it; earlier phases ramp up gradually, only the last phase reaches the peak): {sc['impact_profile']}
Window: {iso(lo)} to {iso(hi)} (all timestamps must fall inside it, format YYYY-MM-DDTHH:MM:SSZ).
Already emitted (keep consistent with it; do not repeat it): {json.dumps(sc['emitted_tail'][-12:])}
Rules: logs must look like real service logs (timestamps aside: logger names, request ids, hosts, durations, stack-trace fragments, error codes), NOT explanations of the cause.
Metrics must drift smoothly from "baseline" towards "degraded" per the secret metrics list, consistent with the phase.
Include 4-6 unrelated, benign events from other services as noise. Emit 12-16 events.
Event shapes: {{"ts","type":"log","service","level":"INFO|WARN|ERROR","message"}} | {{"ts","type":"metric","service","name","value","unit"}} | {{"ts","type":"alert","service","name","message"}} (alerts only when a threshold would genuinely be crossed).
Services allowed: {sorted(known)}. NO "deploy" events (the system emits them).
{'Also include "incident": {"title","body","reporter"} - a ticket written by SUPPORT from the CUSTOMER view of this symptom: ' + plan["customer_symptom"] + '. No internals, no root cause, no service names unless a customer would know them.' if last_phase else ''}
Reply with ONLY one JSON object: {{"events": [...]{', "incident": {...}' if last_phase else ''}}}"""
    cap = IMPACT[sc["expected_severity"]]["max_err_pct"]
    for attempt in (1, 2):
        res = ask_json(prompt, MODEL)
        evs = clean_events(res.get("events", []), lo, hi, known)
        bad = err_pct_violations(evs, cap)
        if not bad: break
        log(f"{sid}: attempt {attempt} violated impact profile {bad[:2]}; regenerating" if attempt == 1 else f"{sid}: still inconsistent")
    else: raise RuntimeError(f"telemetry inconsistent with {sc['expected_severity']} impact profile: {bad[:3]}")
    if len(evs) < 8: raise RuntimeError(f"too few valid events ({len(evs)}); not committing this step")
    if ph == 0:  # causal anchor emitted by Python, not left to the LLM
        t = plan["trigger"]
        evs.append({"ts": iso(hi - timedelta(seconds=30)), "type": "deploy", "service": t["service"],
                    "version": t["version"], "commit": t["commit"], "summary": t["summary"],
                    "files_changed": t.get("files_changed", []), "deployed_by": "ci-pipeline"})
        evs.sort(key=lambda e: e["ts"])
    append_events(evs)
    sc["emitted_tail"] = (sc["emitted_tail"] + [f"{e['ts']} {e['service']} {e['type']} {e.get('message') or e.get('name','')} {e.get('value','')}".strip() for e in evs])[-30:]
    sc["phase"] = ph + 1
    if last_phase:
        inc = res.get("incident") or {}
        if not (inc.get("title") and inc.get("body")): raise RuntimeError("no incident ticket generated")
        ticket = {"id": sid, "title": inc["title"], "status": "open", "severity": None, "labels": [],
                  "assignee": None, "opened_at": iso(anchor), "reporter": inc.get("reporter") or "support@bts-synthetic.example",
                  "body": inc["body"], "comments": []}
        with open(os.path.join(ROOT, "issues", f"{sid}.json"), "w") as f: json.dump(ticket, f, indent=2)
        log(f"{sid}: ticket filed -> issues/{sid}.json  \"{inc['title']}\"")
    save(sc)
    log(f"{sid}: phase {ph+1}/{len(PHASES)} '{name}' emitted {len(evs)} events")
    return True

def cmd_demo(delay, archetype=None, severity=None):
    sid = cmd_new(archetype, severity)
    for i in range(len(PHASES)):
        cmd_step(sid)
        if delay and i < len(PHASES) - 1: time.sleep(delay)
    print(f"READY: {sid}  (next: ./cycle.sh, then python3 evaluator/evaluate.py {sid})")
    return sid

def cmd_status():
    if not os.path.isdir(SCEN_DIR): print("no scenarios"); return
    for n in sorted(os.listdir(SCEN_DIR)):
        if n.endswith(".json"):
            sc = load(n[:-5]); print(sc["incident_id"], f"phase {sc['phase']}/{len(PHASES)}", sc["created_at"])

def cmd_run(interval, mx):
    for i in range(mx):
        log(f"run {i+1}/{mx}"); cmd_demo(0)
        if i < mx - 1: time.sleep(interval)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="c", required=True)
    n = sp.add_parser("new"); n.add_argument("--archetype", choices=list(ARCHETYPES)); n.add_argument("--severity", choices=list(SEV_GUIDE))
    s = sp.add_parser("step"); s.add_argument("id")
    d = sp.add_parser("demo"); d.add_argument("--delay", type=float, default=0)
    d.add_argument("--archetype", choices=list(ARCHETYPES)); d.add_argument("--severity", choices=list(SEV_GUIDE))
    r = sp.add_parser("run"); r.add_argument("--interval", type=float, required=True); r.add_argument("--max", type=int, default=1)
    sp.add_parser("status")
    a = ap.parse_args()
    if a.c == "new": print(cmd_new(a.archetype, a.severity))
    elif a.c == "step": cmd_step(a.id)
    elif a.c == "demo": cmd_demo(a.delay, a.archetype, a.severity)
    elif a.c == "run": cmd_run(a.interval, a.max)
    else: cmd_status()
