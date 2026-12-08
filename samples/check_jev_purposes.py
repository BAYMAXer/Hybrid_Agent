#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查 run 里 Jev 调用的 purpose 分布（验证 transition 是否被关闭）。"""
import json
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
path = sys.argv[1]
from collections import Counter

purposes = Counter()
for line in open(path, encoding="utf-8"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    if e.get("event_type") != "jev_call":
        continue
    call = e.get("call") or {}
    purposes[call.get("purpose") or "?"] += 1
print("jev purposes:", dict(purposes))
transition = purposes.get("action_transition", 0)
print("action_transition calls:", transition)
print("TRANSITION DISABLED OK" if transition == 0 else "TRANSITION STILL ACTIVE!")
