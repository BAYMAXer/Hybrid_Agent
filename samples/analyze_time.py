#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从事件流重建时间分布：决策/核查(按子类型)/规划/grounding 调用耗时 + 空闲时间。"""
import json
import re
import sys
import urllib.request
from collections import defaultdict

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


DUR = re.compile(r"[\u00b7\u2190]\s*(\d+(?:\.\d+)?)ms")
TOK = re.compile(r"tokens=(\d+)")


def main():
    for task_id in sys.argv[1:]:
        data = fetch(f"/tasks/{task_id}/events?limit=3000")
        items = data.get("events") or []
        role_time = defaultdict(float)
        role_count = defaultdict(int)
        role_tokens = defaultdict(int)
        jev_kind_time = defaultdict(float)
        jev_kind_count = defaultdict(int)
        last_kind = {}
        for e in items:
            t = e.get("type")
            role = e.get("role") or ""
            summary = e.get("summary") or ""
            if t == "model_call":
                m = DUR.search(summary)
                dur = float(m.group(1)) / 1000.0 if m else 0.0
                role_time[role] += dur
                role_count[role] += 1
                tk = TOK.search(summary)
                if tk:
                    role_tokens[role] += int(tk.group(1))
            elif t == "jev_call":
                # summary 形如 "本步类型：xxx"
                kind = summary.split("：")[-1].strip() if "：" in summary else summary
                last_kind[e.get("step")] = kind
                # 时间归属到它前面最近的 model_call(verifier)
                if role == "verifier":
                    jev_kind_count[kind] += 1
            elif t == "grounding" or "ground" in (t or ""):
                role_count["grounding_evt"] += 1
        # jev 时间按子类型归集：verifier model_call 后紧跟 jev_call
        prev_verifier_dur = 0.0
        for e in items:
            if e.get("type") == "model_call" and e.get("role") == "verifier":
                m = DUR.search(e.get("summary") or "")
                prev_verifier_dur = float(m.group(1)) / 1000.0 if m else 0.0
            elif e.get("type") == "jev_call":
                kind = (e.get("summary") or "").split("：")[-1].strip()
                jev_kind_time[kind] += prev_verifier_dur
        total_model = sum(role_time.values())
        span = (items[-1]["ts"] - items[0]["ts"]) if items else 0
        print(f"\n===== {task_id} =====  span={span:.0f}s  events={len(items)}")
        for role in sorted(role_time, key=lambda r: -role_time[r]):
            print(f"  {role:10} calls={role_count[role]:>4}  time={role_time[role]:>7.1f}s  "
                  f"avg={role_time[role]/max(1,role_count[role]):>5.2f}s  tokens={role_tokens[role]:>8}")
        print(f"  model total: {total_model:.1f}s ({total_model/max(1,span)*100:.0f}% of span)")
        print("  jev by kind:")
        for kind in sorted(jev_kind_time, key=lambda k: -jev_kind_time[k]):
            print(f"    {kind:22} n={jev_kind_count.get(kind,0):>3}  time={jev_kind_time[kind]:>7.1f}s  "
                  f"avg={jev_kind_time[kind]/max(1,jev_kind_count.get(kind,0)):>5.2f}s")


if __name__ == "__main__":
    main()
