#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从日志中心拉指定任务的模型调用明细，按角色统计延迟/token/次数。"""
import json
import sys
import time
import urllib.request

BASE = "http://10.170.31.148:8003/api/v1"


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def analyze(task_id, label):
    data = fetch(f"/tasks/{task_id}/insight")
    calls = data.get("model_calls") or data.get("models") or []
    if isinstance(calls, dict):
        calls = calls.get("calls") or []
    print(f"\n===== {label} ({task_id}) =====")
    if not calls:
        print("  no model call detail; keys:", list(data.keys()))
        return
    roles = {}
    for c in calls:
        role = c.get("role") or c.get("actor_role") or "?"
        lat = c.get("latency_s") or c.get("duration_s") or 0
        it = c.get("input_tokens") or 0
        ot = c.get("output_tokens") or 0
        err = bool(c.get("error"))
        r = roles.setdefault(role, dict(n=0, lat=0.0, it=0, ot=0, err=0, retries=0))
        r["n"] += 1
        r["lat"] += lat or 0
        r["it"] += it
        r["ot"] += ot
        r["err"] += 1 if err else 0
        if c.get("retry") or c.get("attempt"):
            r["retries"] += 1
    total_lat = 0.0
    for role, r in sorted(roles.items(), key=lambda kv: -kv[1]["lat"]):
        total_lat += r["lat"]
        print(f"  {role:12} n={r['n']:>3}  avg_lat={r['lat']/max(1,r['n']):>6.1f}s  "
              f"sum_lat={r['lat']:>7.1f}s  in_tok={r['it']:>8}  out_tok={r['ot']:>6}  err={r['err']}")
    print(f"  TOTAL model time ~{total_lat:.0f}s")
    issues = data.get("issues") or []
    if issues:
        print(f"  issues ({len(issues)}):")
        for i in issues[:8]:
            print("   -", json.dumps(i, ensure_ascii=False)[:160])


def main():
    summary = json.load(open("samples/mcp-summary.json", encoding="utf-8"))
    by_case = {d["case"]: d for d in summary}
    wanted = sys.argv[1:] or ["browser-012", "browser-015", "browser-016", "browser-006"]
    for case in wanted:
        d = by_case.get(case)
        if not d or not d.get("task_id"):
            print(f"skip {case}: no task_id")
            continue
        try:
            analyze(d["task_id"], case)
        except Exception as exc:
            print(f"{case}: {exc}")


if __name__ == "__main__":
    main()
