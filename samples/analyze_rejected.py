#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印被拒决策的模型原始输出（从父 decision model_call 的 io 里取）。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    task_id = sys.argv[1]
    kind = sys.argv[2] if len(sys.argv) > 2 else "missing_dom_reference"
    data = fetch(f"/tasks/{task_id}/events?limit=3000")
    events = data.get("events") or []
    # 找到目标错误事件的前一个 decision model_call
    prev_decision = None
    shown = 0
    for e in events:
        if e.get("type") == "model_call" and e.get("role") == "decision":
            prev_decision = e
        elif e.get("type") == "decision_format_error":
            if kind and kind not in (e.get("summary") or ""):
                continue
            eid = prev_decision.get("id") if prev_decision else None
            print(f"--- step={e.get('step')} error={e.get('summary')}")
            if not eid:
                print("    (no decision call found)")
                continue
            detail = fetch(f"/tasks/{task_id}/events/{eid}?raw=1")
            io = detail.get("io") or {}
            output = io.get("output_text") or io.get("output") or ""
            print("    model output:", str(output)[:400].replace("\n", " "))
            shown += 1
            if shown >= 12:
                break


if __name__ == "__main__":
    main()
