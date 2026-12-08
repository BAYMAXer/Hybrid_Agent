#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印 CLI 动作的决策意图（command/操作目标）。"""
import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "http://10.170.31.148:8003/api/v1"
TASK = sys.argv[1]
LO, HI = int(sys.argv[2]), int(sys.argv[3])

events = []
with urllib.request.urlopen(f"{BASE}/tasks/{TASK}/events?limit=3000", timeout=60) as r:
    events = json.loads(r.read().decode("utf-8")).get("events") or []
prev_decision = None
for e in events:
    if e.get("type") == "model_call" and e.get("role") == "decision":
        prev_decision = e
    elif e.get("type") == "execution":
        step = e.get("step") or 0
        if not (LO <= step <= HI):
            continue
        summary = (e.get("summary") or "")[:80]
        out = ""
        if prev_decision is not None:
            with urllib.request.urlopen(
                    f"{BASE}/tasks/{TASK}/events/{prev_decision['id']}?raw=1",
                    timeout=60) as r:
                detail = json.loads(r.read().decode("utf-8"))
            out = str((detail.get("io") or {}).get("output_text") or "")[:200]
        print(f"s{step} EXEC: {summary}")
        print(f"     decision: {out.replace(chr(10), ' ')}")
