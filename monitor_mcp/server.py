#!/usr/bin/env python3
"""Local Monitoring MCP server (stdio, JSON-RPC, stdlib only). READ-ONLY.

Exposes ONLY observable data: issues/, telemetry/events.jsonl, deploys/recent.json, runbooks/.
It has no knowledge of the private ground-truth directory and no write tools.
"""
import glob, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAXN = 60

def jload(p):
    with open(p) as f: return json.load(f)

def events():
    p = os.path.join(ROOT, "telemetry", "events.jsonl")
    if not os.path.exists(p): return []
    out = []
    for line in open(p):
        try: out.append(json.loads(line))
        except json.JSONDecodeError: pass
    return out

def filt(evs, a):
    r = [e for e in evs if (not a.get("service") or e.get("service") == a["service"])
         and (not a.get("since") or e["ts"] >= a["since"]) and (not a.get("until") or e["ts"] <= a["until"])]
    return r

def limit(rows, a): return rows[-min(int(a.get("limit") or 30), MAXN):]

def t_list_incidents(a):
    return [{k: i.get(k) for k in ("id", "title", "status", "opened_at", "reporter")}
            for i in sorted((jload(p) for p in glob.glob(os.path.join(ROOT, "issues", "*.json"))), key=lambda i: i["opened_at"])]

def t_get_incident(a):
    p = os.path.join(ROOT, "issues", os.path.basename(str(a.get("id", ""))) + ".json")
    return jload(p) if os.path.exists(p) else {"error": "unknown incident id"}

def t_query_logs(a):
    r = [e for e in filt(events(), a) if e["type"] == "log" and (not a.get("level") or e.get("level") == a["level"].upper())
         and (not a.get("contains") or a["contains"].lower() in e["message"].lower())]
    return limit(r, a)

def t_query_metrics(a):
    return limit([e for e in filt(events(), a) if e["type"] == "metric" and (not a.get("name") or a["name"] in e["name"])], a)

def t_get_alerts(a): return limit([e for e in filt(events(), a) if e["type"] == "alert"], a)

def t_get_deployments(a):
    static = jload(os.path.join(ROOT, "deploys", "recent.json")).get("deploys", [])
    live = [{"service": e["service"], "version": e.get("version"), "deployed_at": e["ts"], "deployed_by": e.get("deployed_by"),
             "commit": e.get("commit"), "summary": e.get("summary"), "files_changed": e.get("files_changed", [])}
            for e in events() if e["type"] == "deploy"]
    rows = [d for d in static + live if (not a.get("service") or d["service"] == a["service"])
            and (not a.get("since") or d["deployed_at"] >= a["since"])]
    return sorted(rows, key=lambda d: d["deployed_at"])[-MAXN:]

def t_list_runbooks(a): return sorted(os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "runbooks", "*.md")))

def t_get_runbook(a):
    p = os.path.join(ROOT, "runbooks", os.path.basename(str(a.get("name", ""))))
    return open(p).read() if os.path.isfile(p) and p.endswith(".md") else {"error": "unknown runbook"}

S = {"type": "string"}
TOOLS = {
    "list_incidents": (t_list_incidents, "List known incidents (id, title, opened_at).", {}),
    "get_incident": (t_get_incident, "Get one incident ticket by id.", {"id": S}),
    "query_logs": (t_query_logs, "Query application logs. Filters: service, level (INFO/WARN/ERROR), contains, since/until (ISO UTC), limit (<=60, newest last).",
                   {"service": S, "level": S, "contains": S, "since": S, "until": S, "limit": {"type": "integer"}}),
    "query_metrics": (t_query_metrics, "Query metric samples. Filters: service, name (substring), since/until, limit.",
                      {"service": S, "name": S, "since": S, "until": S, "limit": {"type": "integer"}}),
    "get_alerts": (t_get_alerts, "Alerts that fired. Filters: service, since/until, limit.",
                   {"service": S, "since": S, "until": S, "limit": {"type": "integer"}}),
    "get_deployments": (t_get_deployments, "Deployment/config-change history. Filters: service, since.", {"service": S, "since": S}),
    "list_runbooks": (t_list_runbooks, "List runbook file names.", {}),
    "get_runbook": (t_get_runbook, "Read a runbook by file name.", {"name": S}),
}

def handle(m):
    meth, id_ = m.get("method"), m.get("id")
    if meth == "initialize":
        return {"protocolVersion": (m.get("params") or {}).get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "monitor", "version": "0.1"}}
    if meth == "ping": return {}
    if meth == "tools/list":
        return {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p}}
                          for n, (_, d, p) in TOOLS.items()]}
    if meth == "tools/call":
        p = m["params"]; fn = TOOLS.get(p["name"])
        if not fn: return {"isError": True, "content": [{"type": "text", "text": "unknown tool"}]}
        try: txt = json.dumps(fn[0](p.get("arguments") or {}), indent=1)
        except Exception as e: return {"isError": True, "content": [{"type": "text", "text": f"error: {e}"}]}
        return {"content": [{"type": "text", "text": txt[:20000]}]}
    if id_ is None: return None          # notification
    raise ValueError(f"method not found: {meth}")

def main():
    for line in sys.stdin:
        if not line.strip(): continue
        m = json.loads(line)
        try: res = handle(m); err = None
        except Exception as e: res, err = None, {"code": -32601, "message": str(e)}
        if m.get("id") is None: continue
        out = {"jsonrpc": "2.0", "id": m["id"]}
        out.update({"error": err} if err else {"result": res})
        sys.stdout.write(json.dumps(out) + "\n"); sys.stdout.flush()

if __name__ == "__main__": main()
