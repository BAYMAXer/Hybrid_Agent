#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深挖一个任务的 verifier 调用模式：类型、延迟、每步分布。"""
import json
import sys
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    task_id = sys.argv[1]
    data = fetch(f"/tasks/{task_id}/events?limit=2000")
    items = data.get("events") or []
    print(f"total events: {len(items)}")
    types = {}
    for e in items:
        t = e.get("type") or "?"
        types[t] = types.get(t, 0) + 1
    print("event types:", json.dumps(types, ensure_ascii=False, sort_keys=True))
    print()
    # 模型调用事件：看 role/summary/耗时
    for e in items:
        if "model" in (e.get("type") or "") or "jev" in (e.get("type") or ""):
            slim = {k: e.get(k) for k in ("seq", "step", "type", "role", "summary", "status")}
            print(json.dumps(slim, ensure_ascii=False)[:300])


if __name__ == "__main__":
    main()
