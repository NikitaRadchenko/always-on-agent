#!/usr/bin/env python3
"""Independent Evaluator. Compares the Investigator's saved report with PRIVATE ground truth.

Reads: <private>/scenarios/<ID>.json (truth) and .agent-state/reports/<ID>.json (investigator output).
Writes: <private>/evaluations.jsonl. Never writes to GitHub and never feeds anything back to the Investigator.
Usage: evaluate.py ID | evaluate.py --all
"""
import json, os, sys
from datetime import datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
from llm import ask_json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE = os.environ.get("SIMIAN_PRIVATE_DIR", os.path.expanduser("~/.simian-army-private"))
RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}

def judge(truth, rep):
    return ask_json(f"""You are a strict, impartial grader of an incident investigation.
GROUND TRUTH root cause: {truth['root_cause']}
GROUND TRUTH causal chain: {json.dumps(truth['plan']['causal_chain'])}
INVESTIGATOR's diagnosis: {rep['likely_root_cause']}
INVESTIGATOR's confidence: {rep['confidence']}
Grade whether the diagnosis identifies the same underlying cause (same change/component AND mechanism).
 "correct": same change/component and essentially the same mechanism.
 "partial": right service/area or symptom chain but wrong or missing mechanism/trigger.
 "incorrect": different cause or only restates symptoms.
Reply with ONLY JSON: {{"verdict": "correct|partial|incorrect", "reason": "one sentence"}}""", "haiku")

def evaluate(iid):
    with open(os.path.join(PRIVATE, "scenarios", f"{iid}.json")) as f: truth = json.load(f)
    with open(os.path.join(ROOT, ".agent-state", "reports", f"{iid}.json")) as f: r = json.load(f)
    rep = r["report"]; v = judge(truth, rep)
    score = {"correct": 1.0, "partial": 0.5}.get(v["verdict"], 0.0)
    fault = truth["fault_service"]
    touched = sorted({t["args"].get("service") for t in r["tool_trace"] if t["args"].get("service")})
    res = {"incident_id": iid, "evaluated_at": datetime.now().isoformat(timespec="seconds"),
           "root_cause_verdict": v["verdict"], "root_cause_score": score, "judge_reason": v["reason"],
           "expected_severity": truth["expected_severity"], "investigator_severity": rep["severity"],
           "severity_exact": rep["severity"] == truth["expected_severity"],
           "severity_off_by": abs(RANK[rep["severity"]] - RANK[truth["expected_severity"]]),
           "time_to_diagnose_s": r["duration_s"], "tool_calls": len(r["tool_trace"]),
           "queried_fault_service": fault in touched, "investigator_confidence": rep["confidence"],
           "true_root_cause": truth["root_cause"], "diagnosed_root_cause": rep["likely_root_cause"],
           "archetype": truth["archetype"], "fault_service": fault}
    with open(os.path.join(PRIVATE, "evaluations.jsonl"), "a") as f: f.write(json.dumps(res) + "\n")
    return res

def show(x):
    print(f"""
==== EVALUATION {x['incident_id']} ====
Ground truth : {x['true_root_cause']}
Diagnosed    : {x['diagnosed_root_cause']}
Root cause   : {x['root_cause_verdict'].upper()} (score {x['root_cause_score']})  - {x['judge_reason']}
Severity     : expected {x['expected_severity']} / got {x['investigator_severity']}  -> {'EXACT' if x['severity_exact'] else 'off by %d' % x['severity_off_by']}
Time to dx   : {x['time_to_diagnose_s']}s using {x['tool_calls']} tool calls (queried fault service '{x['fault_service']}': {x['queried_fault_service']})
Confidence   : {x['investigator_confidence']}""")

if __name__ == "__main__":
    if len(sys.argv) < 2: print(__doc__); sys.exit(2)
    if sys.argv[1] == "--latest":
        d = os.path.join(ROOT, ".agent-state", "reports")
        ids = [max((os.path.join(d, n) for n in os.listdir(d) if n.endswith(".json")), key=os.path.getmtime)]
        ids = [os.path.basename(ids[0])[:-5]]
    else: ids = [n[:-5] for n in sorted(os.listdir(os.path.join(ROOT, ".agent-state", "reports"))) if n.startswith("PROD-6")] if sys.argv[1] == "--all" else [sys.argv[1]]
    for i in ids: show(evaluate(i))
