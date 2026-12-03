#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 phase 汇总任务耗时分布（phase_timing 事件）。"""
import json
import sys
import urllib.request
from collections import defaultdict

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    for task_id in sys.argv[1:]:
        data = fetch(f"/tasks/{task_id}/events?limit=3000")
        items = data.get("events") or []
        phases = defaultdict(float)
        counts = defaultdict(int)
        for e in items:
            if e.get("type") == "phase_timing":
                summary = e.get("summary") or ""
                # summary 形如 "phase=xxx 耗时=1.23s" 之类，尽量解析
                payload = None
                for part in summary.replace("，", " ").split():
                    if part.startswith("phase="):
                        payload = part[6:]
                # 直接从 raw 里拿更稳
                raw = e.get("raw") or {}
                if raw:
                    name = raw.get("phase") or payload or "?"
                    dur = raw.get("duration_s") or raw.get("elapsed") or 0
                    phases[name] += float(dur or 0)
                    counts[name] += 1
                elif payload:
                    counts[payload] += 1
        total = sum(phases.values())
        print(f"\n===== {task_id} =====")
        for name, dur in sorted(phases.items(), key=lambda kv: -kv[1]):
            print(f"  {name:28} {dur:>8.1f}s  n={counts[name]:>4}  avg={dur/max(1,counts[name]):>6.2f}s  {dur/total*100 if total else 0:>5.1f}%")
        print(f"  {'TOTAL':28} {total:>8.1f}s")
        if not phases:
            # 打印一条 phase_timing 原始事件看结构
            for e in items:
                if e.get("type") == "phase_timing":
                    print("sample:", json.dumps(e, ensure_ascii=False)[:500])
                    break


if __name__ == "__main__":
    main()
