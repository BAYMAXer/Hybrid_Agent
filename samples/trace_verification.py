#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印任务最后几步的验收/核查事件详情。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    task_id = sys.argv[1]
    data = fetch(f"/tasks/{task_id}/events?limit=3000")
    for e in data.get("events") or []:
        t = e.get("type") or ""
        if t in ("verification", "step_verification", "jev_transition",
                 "episode_end", "model_call"):
            step = e.get("step")
            summary = (e.get("summary") or "").replace("\n", " ")[:150]
            print(f"s{step} {t:18} {summary}")
            if t == "verification":
                detail = fetch(f"/tasks/{task_id}/events/{e['id']}?raw=1")
                raw = detail.get("raw") or {}
                report = raw.get("report") or {}
                if report:
                    print("      report:", json.dumps(report, ensure_ascii=False)[:400])


if __name__ == "__main__":
    main()
