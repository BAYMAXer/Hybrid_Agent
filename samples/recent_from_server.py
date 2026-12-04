#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从日志中心拉最近任务，找失败的且文件应已生成的。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    data = fetch(f"/tasks?limit={limit}&brief=1")
    tasks = data.get("tasks") or data.get("items") or []
    for t in tasks:
        status = t.get("status")
        tid = t.get("task_id")
        steps = t.get("steps")
        started = t.get("started_at")
        import datetime
        when = datetime.datetime.fromtimestamp(started or 0).strftime("%H:%M:%S") if started else "?"
        print(f"{when} {tid}  {status:10} steps={steps}")
        print(f"    instruction: {(t.get('instruction') or '')[:110]}")


if __name__ == "__main__":
    main()
