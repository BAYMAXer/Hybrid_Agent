#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""找指定用例最近 run 的轨迹（按指令特征匹配）。"""
import glob
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
keyword = sys.argv[1] if len(sys.argv) > 1 else "dbox"
runs = sorted(glob.glob(r"D:\gui_agent_test_home\runs\*\events.jsonl"),
              key=lambda p: os.path.getmtime(p))
target = None
for path in reversed(runs[:20]):
    head = open(path, encoding="utf-8", errors="replace").read(6000)
    if keyword.lower() in head.lower():
        target = path
        break
if target is None:
    print("no matching run found")
    sys.exit(1)
print("run:", os.path.basename(os.path.dirname(target)))
for line in open(target, encoding="utf-8"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    t = e.get("event_type")
    if t == "execution":
        print(f"s{e.get('step')} EXEC: {str(e.get('outcome') or '')[:150]}")
    elif t == "decision_format_error":
        print(f"s{e.get('step')} ERR: {str(e.get('reason') or '')[:120]}")
    elif t == "framework_wait":
        print(f"s{e.get('step')} WAIT: {str(e.get('reason') or e.get('status') or '')[:80]}")
    elif t == "episode_end":
        print(f"END: {str(e.get('outcome') or '')[:250]}")
