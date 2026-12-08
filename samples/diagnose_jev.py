#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Jev 拖后腿诊断：角色耗时分解 + unknown 比例 + 每步 Jev 时延。"""
import json
import re
import sys
import urllib.request
from collections import Counter, defaultdict

BASE = "http://10.170.31.148:8003/api/v1"
DUR = re.compile(r"[\u00b7\u2190]\s*(\d+(?:\.\d+)?)ms")


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    task_id = sys.argv[1]
    events = fetch(f"/tasks/{task_id}/events?limit=3000").get("events") or []

    role_time, role_count, role_slow = defaultdict(float), Counter(), defaultdict(int)
    jev_kind_time, jev_kind_count = defaultdict(float), Counter()
    prev_verifier_ms = 0.0
    unknowns = 0
    verdicts = Counter()
    for e in events:
        t, role, summary = e.get("type"), e.get("role") or "", e.get("summary") or ""
        if t == "model_call":
            m = DUR.search(summary)
            ms = float(m.group(1)) if m else 0.0
            role_time[role] += ms / 1000.0
            role_count[role] += 1
            if role == "verifier" and ms / 1000.0 > 5.0:
                role_slow[role] += 1
            if role == "verifier":
                prev_verifier_ms = ms
        elif t == "jev_call":
            kind = summary.split("：")[-1].strip() if "：" in summary else summary
            jev_kind_time[kind] += prev_verifier_ms / 1000.0
            jev_kind_count[kind] += 1
        elif t == "step_verification":
            if "unknown" in summary:
                unknowns += 1
            for key in ("passed", "failed", "unknown", "running"):
                if f"结果={key}" in summary:
                    verdicts[key] += 1
                    break

    span = events[-1]["ts"] - events[0]["ts"] if events else 0
    total_model = sum(role_time.values())
    print(f"===== {task_id} =====  span={span:.0f}s events={len(events)}")
    print("角色耗时分解：")
    for role in sorted(role_time, key=lambda r: -role_time[r]):
        print(f"  {role:10} calls={role_count[role]:>4}  time={role_time[role]:>7.1f}s"
              f"  avg={role_time[role]/max(1,role_count[role]):>5.2f}s"
              f"  >5s次数={role_slow[role]}")
    print(f"  模型总耗时 {total_model:.0f}s，占任务墙钟 {total_model/max(1,span)*100:.0f}%")
    print("Jev 按调用类型：")
    for kind in sorted(jev_kind_time, key=lambda k: -jev_kind_time[k]):
        print(f"    {kind:22} n={jev_kind_count[kind]:>3}  time={jev_kind_time[kind]:>7.1f}s"
              f"  avg={jev_kind_time[kind]/max(1,jev_kind_count[kind]):>5.2f}s")
    print(f"核查判定分布: {dict(verdicts)}  (unknown 事件 {unknowns} 条)")
    print(f"Jev 占模型耗时: {role_time['verifier']/max(1,total_model)*100:.0f}%"
          f"  Jev 占墙钟: {role_time['verifier']/max(1,span)*100:.0f}%")


if __name__ == "__main__":
    main()
