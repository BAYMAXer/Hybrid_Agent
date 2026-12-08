#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A/B 对比：从日志中心拉 A/B 两组任务的角色耗时与调用数。"""
import json
import re
import sys
import urllib.request
from collections import defaultdict

BASE = "http://10.170.31.148:8003/api/v1"
DUR = re.compile(r"[\u00b7\u2190]\s*(\d+(?:\.\d+)?)ms")


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def role_stats(task_id):
    events = fetch(f"/tasks/{task_id}/events?limit=3000").get("events") or []
    time_by, count_by = defaultdict(float), defaultdict(int)
    span = events[-1]["ts"] - events[0]["ts"] if events else 0
    for e in events:
        if e.get("type") == "model_call":
            m = DUR.search(e.get("summary") or "")
            if m:
                time_by[e.get("role") or "?"] += float(m.group(1)) / 1000.0
                count_by[e.get("role") or "?"] += 1
    return dict(time_by), dict(count_by), span


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    groups = {
        "A(基线 transition开)": ["dfbfbed80819"],   # 12-04 012
    }
    # B 组：今天的三个 task_id 需要传入
    b_ids = sys.argv[1:]
    groups["B(transition关)"] = b_ids
    for label, ids in groups.items():
        print(f"===== {label} =====")
        agg_t, agg_c, total_span = defaultdict(float), defaultdict(int), 0.0
        for tid in ids:
            t, c, span = role_stats(tid)
            for k, v in t.items():
                agg_t[k] += v
            for k, v in c.items():
                agg_c[k] += v
            total_span += span
        for role in sorted(agg_t, key=lambda r: -agg_t[r]):
            print(f"  {role:10} calls={agg_c[role]:>3}  time={agg_t[role]:>7.1f}s  "
                  f"avg={agg_t[role]/max(1,agg_c[role]):>5.2f}s")
        print(f"  wall clock total: {total_span:.0f}s  (jev={agg_t['verifier']:.0f}s, "
              f"占 {agg_t['verifier']/max(1,total_span)*100:.0f}%)")


if __name__ == "__main__":
    main()
