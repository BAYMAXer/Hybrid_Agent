# -*- coding: utf-8 -*-
"""汇总 16 条用例的效率报告：状态/步数/耗时/token，输出 Excel。

用法：
    python samples/make_report.py            # 读 samples/<case>/summary.json
    python samples/make_report.py --out 报告.xlsx
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
RUNS_ROOT = Path(r"D:\gui_agent_test_home\runs")


def case_url(instruction: str) -> str:
    match = re.search(r"https?://[^，,\s]+", instruction or "")
    return match.group(0)[:80] if match else (instruction or "")[:60]


def find_run_dir(instruction: str):
    """按 instruction 里的 URL 匹配最近的 run 目录（含 token 统计）。"""
    needle = case_url(instruction)
    if not needle:
        return None
    for run_dir in sorted(RUNS_ROOT.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        events = run_dir / "events.jsonl"
        if not events.is_file():
            continue
        try:
            head = events.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            continue
        if needle in head:
            return run_dir
    return None


def token_stats(run_dir):
    """统计该 run 的决策模型 token（input/output）与调用次数。"""
    if run_dir is None:
        return {"input_tokens": 0, "output_tokens": 0, "calls": 0, "model": ""}
    input_total = output_total = calls = 0
    model = ""
    events = run_dir / "events.jsonl"
    if events.is_file():
        for line in events.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("event_type") != "model_call":
                continue
            call = event.get("call") or {}
            usage = call.get("usage") or {}
            input_total += int(usage.get("input_tokens") or 0)
            output_total += int(usage.get("output_tokens") or 0)
            calls += 1
            model = call.get("model") or model
    return {"input_tokens": input_total, "output_tokens": output_total,
            "calls": calls, "model": model}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "samples" / "browser用户用例效率报告.xlsx"))
    args = parser.parse_args()

    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    # 回归按 001→016 顺序串行执行，run 目录按 mtime 降序即 016→001；
    # 逆序消耗未匹配的 run 目录，避免同 URL 用例（003/004/005 等）串数据。
    run_dirs = sorted(RUNS_ROOT.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    used = set()
    cache = {}
    for run_dir in run_dirs:
        events = run_dir / "events.jsonl"
        if events.is_file():
            try:
                cache[run_dir] = events.read_text(encoding="utf-8", errors="replace")[:20000]
            except OSError:
                pass

    def stats_for(instruction):
        needle = case_url(instruction)
        for run_dir in run_dirs:
            if run_dir in used or run_dir not in cache:
                continue
            if needle and needle in cache[run_dir]:
                used.add(run_dir)
                input_total = output_total = calls = 0
                model = ""
                for line in (run_dir / "events.jsonl").read_text(
                        encoding="utf-8", errors="replace").splitlines():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get("event_type") != "model_call":
                        continue
                    call = event.get("call") or {}
                    usage = call.get("usage") or {}
                    input_total += int(usage.get("input_tokens") or 0)
                    output_total += int(usage.get("output_tokens") or 0)
                    calls += 1
                    model = call.get("model") or model
                return {"input_tokens": input_total, "output_tokens": output_total,
                        "calls": calls, "model": model}
        return {"input_tokens": 0, "output_tokens": 0, "calls": 0, "model": ""}

    rows = []
    for case in reversed(cases):
        case_id = case["用例编号"]
        summary_path = ROOT / "samples" / case_id / "summary.json"
        summary = {}
        if summary_path.is_file():
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except ValueError:
                summary = {}
        stats = stats_for(case.get("任务提示词（prompt.txt）", ""))
        # MCP 批量跑（mcp_run_cases.py）把 token 统计直接写进 summary.json，优先使用。
        if summary.get("input_tokens") or summary.get("model_calls"):
            stats = {"input_tokens": int(summary.get("input_tokens") or 0),
                     "output_tokens": int(summary.get("output_tokens") or 0),
                     "calls": int(summary.get("model_calls") or 0),
                     "model": summary.get("model") or ""}
        rows.append({
            "case": case_id,
            "name": case.get("用例名称", ""),
            "difficulty": case.get("难度", ""),
            "status": summary.get("status") or "未运行",
            "steps": summary.get("steps"),
            "duration_s": summary.get("duration_s"),
            "termination": summary.get("termination_reason") or "",
            "input_tokens": stats["input_tokens"],
            "output_tokens": stats["output_tokens"],
            "total_tokens": stats["input_tokens"] + stats["output_tokens"],
            "model_calls": stats["calls"],
            "model": stats["model"],
            "baseline_steps": case.get("基线轮数"),
            "baseline_duration_s": case.get("基�耗时(秒)") or case.get("基线耗时(秒)"),
            "baseline_cost": case.get("基线成本(USD)"),
        })
    rows.reverse()

    wb = Workbook()
    ws = wb.active
    ws.title = "效率报告"
    headers = ["用例编号", "用例名称", "难度", "结果", "步数", "耗时(秒)",
               "决策输入tokens", "决策输出tokens", "总tokens", "模型调用次数",
               "终止原因", "基线轮数", "基线耗时(秒)", "基线成本(USD)",
               "步数/基线", "耗时/基线"]
    ws.append(headers)
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ok_fill = PatternFill("solid", fgColor="C6EFCE")
    bad_fill = PatternFill("solid", fgColor="FFC7CE")
    for row in rows:
        steps = row["steps"]
        duration = row["duration_s"]
        base_steps = row["baseline_steps"]
        base_duration = row["baseline_duration_s"]
        ws.append([
            row["case"], row["name"], row["difficulty"], row["status"],
            steps if steps is not None else "", duration if duration is not None else "",
            row["input_tokens"], row["output_tokens"], row["total_tokens"],
            row["model_calls"], row["termination"],
            base_steps, base_duration, row["baseline_cost"],
            (round(steps / base_steps, 2) if isinstance(steps, (int, float))
             and isinstance(base_steps, (int, float)) and base_steps else ""),
            (round(duration / base_duration, 2) if isinstance(duration, (int, float))
             and isinstance(base_duration, (int, float)) and base_duration else ""),
        ])
        status_cell = ws.cell(ws.max_row, 4)
        if row["status"] == "succeeded":
            status_cell.fill = ok_fill
        elif row["status"] in ("failed", "未运行"):
            status_cell.fill = bad_fill

    total_row = len(rows) + 2
    ws.cell(total_row, 1, "汇总").font = Font(bold=True)
    ws.cell(total_row, 5, f"=AVERAGE(E2:E{len(rows)+1})")
    ws.cell(total_row, 6, f"=AVERAGE(F2:F{len(rows)+1})")
    ws.cell(total_row, 9, f"=SUM(I2:I{len(rows)+1})")
    ws.cell(total_row, 10, f"=SUM(J2:J{len(rows)+1})")
    passed = sum(1 for r in rows if r["status"] == "succeeded")
    ws.cell(total_row, 4, f"{passed}/{len(rows)} 通过").font = Font(bold=True)

    widths = [13, 26, 8, 12, 8, 10, 15, 15, 13, 13, 16, 10, 13, 13, 11, 11]
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    wb.save(args.out)
    print(f"written {args.out} rows={len(rows)} passed={passed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
