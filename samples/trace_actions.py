#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印任务全部执行动作与恢复事件（诊断卡住模式）。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    task_id = sys.argv[1]
    with urllib.request.urlopen(f"{BASE}/tasks/{task_id}/events?limit=3000", timeout=60) as r:
        events = json.loads(r.read().decode("utf-8")).get("events") or []
    for e in events:
        if e.get("type") in ("execution", "framework_recovery", "episode_end",
                             "decision_format_error"):
            s = (e.get("summary") or "").replace("\n", " ")[:95]
            print(f"s{e.get('step') or 0:>3} {e.get('type')[:18]:18} {s}")


if __name__ == "__main__":
    main()
