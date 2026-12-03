#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印任务每步的决策原文（target/ref），以及 grounding 调用。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    task_id = sys.argv[1]
    steps = set(int(s) for s in sys.argv[2:]) if len(sys.argv) > 2 else None
    data = fetch(f"/tasks/{task_id}/events?limit=3000")
    events = data.get("events") or []
    prev_decision = None
    for e in events:
        t = e.get("type")
        step = e.get("step")
        if t == "model_call" and e.get("role") == "decision":
            prev_decision = e
        elif t == "model_call" and e.get("role") == "grounder":
            print(f"s{step} GROUNDING: {(e.get('summary') or '')[:80]}")
        elif t == "execution" and (steps is None or step in steps):
            out = ""
            if prev_decision is not None:
                detail = fetch(f"/tasks/{task_id}/events/{prev_decision['id']}?raw=1")
                out = str((detail.get("io") or {}).get("output_text") or "")[:260]
            print(f"s{step} EXEC {(e.get('summary') or '')[:80]}")
            print(f"      decision: {out.replace(chr(10), ' ')}")


if __name__ == "__main__":
    main()
