#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印一个任务指定步骤区间的事件流（决策意图/执行/核查结论）。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    task_id = sys.argv[1]
    lo, hi = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (1, 999)
    data = fetch(f"/tasks/{task_id}/events?limit=3000")
    for e in data.get("events") or []:
        step = e.get("step")
        if step is None or not (lo <= step <= hi):
            continue
        t = e.get("type") or ""
        if t in ("model_call", "jev_call", "decision_format_error", "execution",
                 "decision_mode", "step_verification", "jev_transition",
                 "execution_attempt", "action_context", "route", "step_progress",
                 "framework_recovery", "framework_wait", "transition"):
            summary = (e.get("summary") or "")[:150]
            print(f"s{step:>3} seq={e['seq']:>4} {t:22} {summary}")


if __name__ == "__main__":
    main()
