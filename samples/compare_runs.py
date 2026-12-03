#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""优化前后对比：新 summary.json vs 基线 mcp-summary.json。"""
import json
import sys

NEW = sys.argv[1] if len(sys.argv) > 1 else "samples/summary.json"
OLD = sys.argv[2] if len(sys.argv) > 2 else "samples/mcp-summary.json"


def load(path):
    data = json.load(open(path, encoding="utf-8"))
    return {d["case"]: d for d in data}


def main():
    old = load(OLD)
    new = load(NEW)
    header = ["case", "old_ok", "new_ok", "old_steps", "new_steps", "old_s", "new_s"]
    print(("{:>12}" * len(header)).format(*header))
    tot_old_s = tot_new_s = tot_old_st = tot_new_st = 0
    fails = []
    for case in sorted(old):
        o, n = old.get(case), new.get(case)
        if n is None:
            print(f"{case:>12}  MISSING IN NEW RUN")
            fails.append(case)
            continue
        o_ok = bool(o.get("success"))
        n_ok = bool(n.get("success"))
        o_s = o.get("duration_s") or 0
        n_s = n.get("duration_s") or 0
        o_st = o.get("steps") or 0
        n_st = n.get("steps") or 0
        tot_old_s += o_s
        tot_new_s += n_s
        tot_old_st += o_st
        tot_new_st += n_st
        if not n_ok:
            fails.append(case)
        print(f"{case:>12} {str(o_ok):>8} {str(n_ok):>8} {o_st:>10} {n_st:>9} {o_s:>7.0f} {n_s:>6.0f}")
    n_cases = len(old)
    print("-" * (12 * len(header)))
    print(f"{'TOTAL':>12} {'':>8} {'':>8} {tot_old_st:>10} {tot_new_st:>9} {tot_old_s:>7.0f} {tot_new_s:>6.0f}")
    print()
    print(f"success: old {sum(1 for c in old if old[c].get('success'))}/{n_cases}"
          f"  new {sum(1 for c in new if new.get(c, {}).get('success'))}/{n_cases}")
    print(f"steps total: {tot_old_st} -> {tot_new_st} ({tot_new_st - tot_old_st:+d})")
    print(f"duration total: {tot_old_s:.0f}s -> {tot_new_s:.0f}s ({tot_new_s - tot_old_s:+.0f}s)")
    if fails:
        print("FAILED CASES:", ", ".join(fails))
    else:
        print("ALL CASES PASSED")


if __name__ == "__main__":
    main()
