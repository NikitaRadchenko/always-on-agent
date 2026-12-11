"""Tiny shared helper: one-shot, tool-less `claude -p` call that returns a JSON object."""
import json, re, subprocess

def ask_json(prompt, model="haiku", timeout=180, retries=2):
    last = ""
    for _ in range(retries + 1):
        r = subprocess.run(["claude", "-p", "--model", model, "--tools", "", "--no-session-persistence",
                            "--disable-slash-commands"], input=prompt, capture_output=True,
                           text=True, timeout=timeout, cwd="/tmp")
        if r.returncode == 0:
            m = re.search(r"\{.*\}", r.stdout, re.S)
            if m:
                try: return json.loads(m.group(0))
                except json.JSONDecodeError as e: last = f"bad JSON: {e}"
            else: last = "no JSON in output"
        else: last = f"claude exit {r.returncode}: {r.stderr.strip()[:200]}"
    raise RuntimeError(last)
