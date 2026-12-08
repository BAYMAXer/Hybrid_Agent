#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深挖 dbox 失败：观察错误 + download 事件 + 断点。"""
import glob
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
runs = [p for p in sorted(glob.glob(r"D:\gui_agent_test_home\runs\*\events.jsonl"),
                          key=lambda p: os.path.getmtime(p))
        if "dbox" in open(p, encoding="utf-8", errors="replace").read(6000).lower()]
path = runs[-1]
print("run:", os.path.basename(os.path.dirname(path)))
for line in open(path, encoding="utf-8"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    t = e.get("event_type")
    if t == "observation":
        info = (e.get("observation") or {}) if isinstance(e.get("observation"), dict) else {}
        # observation 可能是字符串描述
        obs = e.get("observation")
        if isinstance(obs, dict):
            err = obs.get("info", {}).get("observation_errors") or []
            if err:
                print("OBS-ERR:", err[:2])
    elif t == "observation_unavailable":
        print("OBS-UNAVAILABLE:", str(e.get("reason") or "")[:120])
    elif t == "framework_recovery":
        print("RECOVERY:", str(e.get("status") or "")[:60])
    elif t == "execution":
        out = str(e.get("outcome") or "")
        if "error" in out.lower() or "stale" in out.lower() or "not_found" in out.lower():
            print("EXEC-ERR:", out[:150])
