#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""列出看板上所有机器的最近任务（找同事机器的任务）。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    machines = fetch("/machines")["machines"]
    for m in machines:
        print(f"machine {m['machine_id'][:8]} {m['name']} tasks={m.get('tasks')}")
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    data = fetch(f"/tasks?limit={limit}&brief=1")
    tasks = data.get("tasks") or data.get("items") or []
    import datetime
    for t in tasks:
        when = datetime.datetime.fromtimestamp(t.get("started_at") or 0).strftime("%m-%d %H:%M")
        print(f"{when} {t.get('task_id')} {t.get('machine_id', '')[:8]} {t.get('status'):9} "
              f"steps={t.get('steps')} {(t.get('instruction') or '')[:60]}")


if __name__ == "__main__":
    main()
