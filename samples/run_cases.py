"""跑 browser用例清单.xlsx 里的样例：每条用例启动一个独立的 gui-agent 进程。

用法：
    python samples/run_cases.py browser-001 browser-002
    python samples/run_cases.py --all --max-steps 24
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "dist" / "gui-agent" / "gui-agent.exe"
CASES = ROOT / "cases.json"
OUT_ROOT = ROOT / "samples"


def load_cases():
    return json.loads(CASES.read_text(encoding="utf-8"))


def expected_names(case) -> list[str]:
    """参考答案列里可能写 ``[文件] xxx`` 或以换行分隔。"""
    raw = str(case.get("参考答案文件列表") or "")
    names = []
    for line in raw.splitlines():
        name = line.strip().removeprefix("[文件]").strip()
        if name:
            names.append(name)
    return names


def run_case(case, *, max_steps: int, wait_s: int, settings: str) -> dict:
    case_id = case["用例编号"]
    work = OUT_ROOT / case_id
    output = work / "output"
    output.mkdir(parents=True, exist_ok=True)
    instruction = case["任务提示词（prompt.txt）"].replace("@输出结果", str(output))
    command = [str(EXE), "--task", instruction, "--max-steps", str(max_steps),
               "--wait", str(wait_s), "--log-level", "INFO"]
    if settings:
        command += ["--settings", settings]
    started = time.time()
    print(f"\n===== {case_id} {case['用例名称']} =====", flush=True)
    print(instruction, flush=True)
    proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=str(ROOT))
    (work / "stdout.json").write_text(proc.stdout or "", encoding="utf-8")
    (work / "stderr.log").write_text(proc.stderr or "", encoding="utf-8")
    result = {}
    try:
        result = json.loads(proc.stdout[proc.stdout.find("{"):])
    except ValueError:
        result = {"raw_stdout": (proc.stdout or "")[-2000:]}
    summary = {
        "case": case_id, "name": case["用例名称"], "exit_code": proc.returncode,
        "status": result.get("status"), "success": (result.get("result") or {}).get("success"),
        "steps": (result.get("result") or {}).get("steps"),
        "termination_reason": (result.get("result") or {}).get("termination_reason"),
        "answer": (result.get("result") or {}).get("answer"),
        "duration_s": round(time.time() - started, 1),
        "output_dir": str(output),
        "output_files": sorted(p.name for p in output.glob("*")) if output.is_dir() else [],
        "expected_files": expected_names(case),
    }
    summary["missing_files"] = sorted(set(summary["expected_files"]) - set(summary["output_files"]))
    summary["artifacts_ok"] = not summary["missing_files"]
    (work / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("case_ids", nargs="*")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--max-steps", type=int, default=20)
    parser.add_argument("--wait", type=int, default=900)
    parser.add_argument("--settings", default=os.path.join(
        os.environ.get("LOCALAPPDATA", ""), "GuiAgent", "settings.json"))
    args = parser.parse_args()

    cases = load_cases()
    by_id = {case["用例编号"]: case for case in cases}
    if args.all:
        selected = cases
    else:
        selected = [by_id[case_id] for case_id in args.case_ids if case_id in by_id]
    if not selected:
        parser.error("没有匹配的用例；可用编号：" + ", ".join(by_id))
    if not EXE.is_file():
        parser.error(f"找不到 {EXE}，请先打包")

    summaries = [run_case(case, max_steps=args.max_steps, wait_s=args.wait,
                          settings=args.settings) for case in selected]
    OUT_ROOT.mkdir(exist_ok=True)
    (OUT_ROOT / "summary.json").write_text(
        json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(s.get("success") for s in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())
