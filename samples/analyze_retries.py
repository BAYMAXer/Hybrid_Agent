#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统计 16 条用例的 decision_format_error 类型分布和浪费的决策调用。"""
import json
import re
import urllib.request
from collections import Counter, defaultdict

BASE = "http://10.170.31.148:8003/api/v1"
DUR = re.compile(r"[\u00b7\u2190]\s*(\d+(?:\.\d+)?)ms")


def fetch(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    summary = json.load(open("samples/mcp-summary.json", encoding="utf-8"))
    grand = Counter()
    wasted_calls = 0
    wasted_seconds = 0.0
    per_case = []
    for d in summary:
        task_id = d.get("task_id")
        if not task_id:
            continue
        data = fetch(f"/tasks/{task_id}/events?limit=3000")
        items = data.get("events") or []
        errors = [e for e in items if e.get("type") == "decision_format_error"]
        kinds = Counter()
        for e in errors:
            # error_type 在 summary 里：形如 "retry · click_frame_required"
            s = e.get("summary") or ""
            kind = s.split("\u00b7")[-1].strip() if "\u00b7" in s else s
            kinds[kind] += 1
        # 浪费的决策调用数 = format_error 数（每个错误对应一次被拒的决策调用）
        n_err = len(errors)
        wasted_calls += n_err
        # 估算浪费时间：用该任务 decision 平均延迟
        dec = [e for e in items if e.get("type") == "model_call" and e.get("role") == "decision"]
        durs = []
        for e in dec:
            m = DUR.search(e.get("summary") or "")
            if m:
                durs.append(float(m.group(1)) / 1000.0)
        avg = sum(durs) / len(durs) if durs else 10.0
        wasted_seconds += n_err * avg
        grand.update(kinds)
        per_case.append((d["case"], n_err, dict(kinds), n_err * avg))
    print(f"{'case':14} {'errors':>6} {'wasted_s':>9}  kinds")
    for case, n, kinds, w in sorted(per_case, key=lambda x: -x[1]):
        if n:
            print(f"{case:14} {n:>6} {w:>9.0f}  {json.dumps(kinds, ensure_ascii=False)}")
    print()
    print("TOTAL wasted decision calls:", wasted_calls)
    print("TOTAL wasted decision seconds: %.0f" % wasted_seconds)
    print("error kinds:", json.dumps(dict(grand.most_common()), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
