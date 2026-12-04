#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印任务某一步的全部事件（含 error/summary），用于诊断。"""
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
        if step is None or not (lo <= (step or 0) <= hi):
            continue
        t = e.get("type") or ""
        summary = (e.get("summary") or "").replace("\n", " ")[:130]
        err = (e.get("error") or "")[:80]
        print(f"s{step:>3} seq={e['seq']:>4} {t:24} {summary} {('| ' + err) if err else ''}")


if __name__ == "__main__":
    main()
