#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇总 16 条 MCP 用例的效率指标。"""
import json

data = json.load(open("samples/mcp-summary.json", encoding="utf-8"))
header = ["case", "steps", "dur_s", "in_tok", "out_tok", "calls", "s/step", "tok/step"]
print(("{:>14}" * len(header)).format(*header))
total = dict(steps=0, dur=0, in_tok=0, out_tok=0, calls=0)
rows = []
for d in data:
    s = d.get("steps") or 0
    dur = d.get("duration_s") or 0
    it = d.get("input_tokens") or 0
    ot = d.get("output_tokens") or 0
    mc = d.get("model_calls") or 0
    total["steps"] += s
    total["dur"] += dur
    total["in_tok"] += it
    total["out_tok"] += ot
    total["calls"] += mc
    sps = dur / s if s else 0
    tps = (it + ot) / s if s else 0
    rows.append((d["case"], s, dur, it, ot, mc, sps, tps))
    print(f"{d['case']:>14} {s:>5} {dur:>6.0f} {it:>7} {ot:>7} {mc:>5} {sps:>6.1f} {tps:>8.0f}")
n = len(data)
print("-" * (14 * len(header)))
print(f"{'TOTAL':>14} {total['steps']:>5} {total['dur']:>6.0f} "
      f"{total['in_tok']:>7} {total['out_tok']:>7} {total['calls']:>5}")
print(f"{'AVG':>14} {total['steps']/n:>5.1f} {total['dur']/n:>6.0f} "
      f"{total['in_tok']/n:>7.0f} {total['out_tok']/n:>7.0f} {total['calls']/n:>5.1f}")
print()
print("model calls per step:", round(total["calls"] / max(1, total["steps"]), 2))
print("avg seconds per step:", round(total["dur"] / max(1, total["steps"]), 1))
print("avg input tokens per call:", round(total["in_tok"] / max(1, total["calls"])))
