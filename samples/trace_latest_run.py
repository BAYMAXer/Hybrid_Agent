#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打印最近一个 run 的动作轨迹（含 CLI archive_check 反馈）。"""
import glob
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
runs = sorted(glob.glob(r"D:\gui_agent_test_home\runs\*\events.jsonl"),
              key=lambda p: os.path.getmtime(p))
path = runs[-1]
print("run:", os.path.basename(os.path.dirname(path)))
for line in open(path, encoding="utf-8"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    t = e.get("event_type")
    if t == "execution":
        info = str(e.get("outcome") or "")[:160]
        print(f"s{e.get('step')} EXEC: {info}")
    elif t == "decision_format_error":
        print(f"s{e.get('step')} ERR: {str(e.get('reason') or '')[:120]}")
    elif t == "episode_end":
        print(f"s{e.get('step')} END: {str(e.get('outcome') or '')[:200]}")
