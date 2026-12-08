#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对比两次 010 失败 run 的动作与下载事件。"""
import glob
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
runs = [p for p in sorted(glob.glob(r"D:\gui_agent_test_home\runs\*\events.jsonl"),
                          key=lambda p: os.path.getmtime(p))
        if "dbox" in open(p, encoding="utf-8", errors="replace").read(6000).lower()]
for path in runs[-2:]:
    print("=" * 60)
    print("run:", os.path.basename(os.path.dirname(path)))
    for line in open(path, encoding="utf-8"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t = e.get("event_type")
        if t == "execution":
            out = str(e.get("outcome") or "")
            short = out[:130]
            download = "download" in out.lower()
            print(f"  EXEC{'[DL]' if download else ''}: {short}")
        elif t == "framework_wait":
            print(f"  WAIT: {str(e.get('status') or '')[:60]}")
        elif t == "step_verification":
            s = str(e.get("report", {}).get("status") or e.get("outcome") or "")[:60]
            if "download" in str(e).lower():
                print(f"  VERIFY-DL: {s}")
        elif t == "episode_end":
            print(f"  END: {str(e.get('outcome') or '')[:180]}")
