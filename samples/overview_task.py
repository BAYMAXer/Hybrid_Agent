#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""概览一个任务的每步动作与关键事件（执行/grounding/格式错误/等待）。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    task_id = sys.argv[1]
    data = fetch(f"/tasks/{task_id}/events?limit=3000")
    for e in data.get("events") or []:
        t = e.get("type") or ""
        if t in ("execution", "decision_format_error", "framework_wait",
                 "framework_recovery", "auto_finish_files_verified", "episode_end",
                 "step_progress", "jev_transition"):
            summary = (e.get("summary") or "")[:110]
            step = e.get("step")
            print(f"s{step:>3} {t:26} {summary}")


if __name__ == "__main__":
    main()
