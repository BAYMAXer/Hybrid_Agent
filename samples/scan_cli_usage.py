#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描最近任务的 CLI 执行与验证情况（cli_checks/退出码/文件回读）。"""
import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "http://10.170.31.148:8003/api/v1"
LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 12


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


tasks = fetch(f"/tasks?limit={LIMIT}&brief=1").get("tasks") or []
for t in tasks:
    tid = t["task_id"]
    events = fetch(f"/tasks/{tid}/events?limit=3000").get("events") or []
    cli_execs, cli_checks, cli_unknown = [], [], 0
    for e in events:
        if e.get("type") != "execution":
            continue
        summary = e.get("summary") or ""
        if "cli" in summary.lower() or "CLI" in summary:
            cli_execs.append((e.get("step"), summary[:70]))
    # cli_checks 在 observation 的 info 里
    for e in events:
        if e.get("type") == "step_verification":
            s = e.get("summary") or ""
            if "cli" in s.lower():
                cli_checks.append((e.get("step"), s[:60]))
    if cli_execs:
        print(f"== {tid} {t.get('status')} steps={t.get('steps')}")
        for step, s in cli_execs[:6]:
            print(f"   s{step} EXEC: {s}")
        for step, s in cli_checks[:3]:
            print(f"   s{step} VERIFY: {s}")
