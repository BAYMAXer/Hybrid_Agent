#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深挖任务里 CLI 动作的核查链路：执行详情+核查判定。"""
import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    task_id = sys.argv[1]
    events = fetch(f"/tasks/{task_id}/events?limit=3000").get("events") or []
    for e in events:
        t = e.get("type")
        if t == "execution":
            summary = (e.get("summary") or "")
            if "cli" in summary.lower():
                print(f"s{e.get('step')} EXEC-CLI: {summary[:90]}")
        elif t == "decision_format_error":
            reason = (e.get("error") or (e.get("summary") or ""))[:80]
            if "cli" in reason.lower() or "压缩" in reason or "rename" in reason:
                print(f"s{e.get('step')} FORMAT-ERR: {reason}")
        elif t == "step_verification":
            s = e.get("summary") or ""
            if "cli" in s.lower() or "核查" in s:
                print(f"s{e.get('step')} VERIFY: {s[:80]}")


if __name__ == "__main__":
    main()
