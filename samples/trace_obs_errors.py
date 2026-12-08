#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dbox run 的 observation 错误明细（error_code）。"""
import glob
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
runs = [p for p in sorted(glob.glob(r"D:\gui_agent_test_home\runs\*\events.jsonl"),
                          key=lambda p: os.path.getmtime(p))
        if "dbox" in open(p, encoding="utf-8", errors="replace").read(6000).lower()]
path = runs[-1]
for line in open(path, encoding="utf-8"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    if e.get("event_type") != "observation":
        continue
    obs = e.get("observation")
    if isinstance(obs, str):
        if "error" in obs.lower() or "fail" in obs.lower():
            print("OBS(string):", obs[:150])
        continue
    if not isinstance(obs, dict):
        continue
    info = obs.get("info") or {}
    errs = info.get("observation_errors") or []
    code = info.get("error_code") or ""
    if errs or code:
        step = e.get("step")
        print(f"s{step} OBS: code={code} errors={[str(x)[:80] for x in errs[:2]]}")
