"""跑 browser用例清单.xlsx 里的样例：每条用例启动一个独立的 gui-agent 进程。

用法：
    python samples/run_cases.py browser-001 browser-002
    python samples/run_cases.py --all --max-steps 24
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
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
        if not name:
            continue
        # 002 等任务明确要求解压后删除压缩包，参考答案列却仍含 zip；
        # 以任务描述为准，不把已删除的压缩包当验收目标。
        if name.lower().endswith(".zip") and "删除压缩包" in str(case.get("任务提示词（prompt.txt）") or ""):
            continue
        names.append(name)
    return names


def prepare_job_home(slot: int, base_home: Path) -> Path:
    """并发 slot 的隔离 home：复制 settings.json、播种 chrome-profile（登录态）。"""
    home = base_home / f"job{slot + 1}"
    home.mkdir(parents=True, exist_ok=True)
    settings_src = base_home / "settings.json"
    settings_dst = home / "settings.json"
    if settings_src.is_file() and not settings_dst.is_file():
        shutil.copyfile(settings_src, settings_dst)
    # 共享物理机身份：否则每个 job 生成新 machine_id，看板出现重复机器。
    # 强制覆盖（与 MCP WorkerPool 一致）：旧 job home 里残留的错误身份要被纠正；
    # base home 没有 machine.json 时跳过，由 machine_identity 规范位置回退兜底。
    machine_src = base_home / "machine.json"
    if machine_src.is_file():
        shutil.copyfile(machine_src, home / "machine.json")
    profile_src = base_home / "chrome-profile"
    profile_dst = home / "chrome-profile"
    if profile_src.is_dir() and not profile_dst.is_dir():
        def ignore(path, names):
            return {n for n in names if n in {
                "lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie",
                "LOCK", "LOG", "LOG.old", "MANIFEST-000001", "000003.log"}}
        try:
            shutil.copytree(profile_src, profile_dst, ignore=ignore)
        except OSError:
            pass  # SSO 自动登录兜底
    return home


def run_case(case, *, max_steps: int, wait_s: int, settings: str, runner: str = "python",
             env_extra: dict | None = None) -> dict:
    case_id = case["用例编号"]
    work = OUT_ROOT / case_id
    output = work / "output"
    shutil.rmtree(output, ignore_errors=True)
    output.mkdir(parents=True, exist_ok=True)
    instruction = case["任务提示词（prompt.txt）"].replace("@输出结果", str(output))
    # 清单里部分 prompt 仍指向旧编号（如 015 指向 browser-012），
    # 统一改写到本条真实 output，否则下载成功也会被判 artifact_missing。
    instruction = re.sub(r"[A-Za-z]:\\[^，。\n]*?samples\\browser-\d+\\output",
                         lambda _m: str(output), instruction)
    expected = expected_names(case)
    expected_paths = [str(output / name) for name in expected]
    if runner == "python":
        command = [sys.executable, "-m", "hybrid_agent.exe_main"]
    else:
        command = [str(EXE)]
    command += ["--task", instruction, "--max-steps", str(max_steps),
                "--wait", str(wait_s), "--log-level", "INFO", "--output-dir", str(output),
                "--run-mode", "local"]
    for path in expected_paths:
        command += ["--expect-file", path]
    if settings:
        command += ["--settings", settings]
    started = time.time()
    print(f"\n===== {case_id} {case['用例名称']} =====", flush=True)
    print(instruction, flush=True)
    spawn_env = os.environ.copy()
    # 并行由 run_cases --jobs 自己管理；子进程内部禁止再套 WorkerPool
    # （否则 --task 读到生产 settings 的 workers>1 会嵌套派发）。
    spawn_env["GUI_AGENT_WORKERS"] = "1"
    if env_extra:
        spawn_env.update({str(k): str(v) for k, v in env_extra.items()})
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace",
                            cwd=str(ROOT), bufsize=1, env=spawn_env)
    error_lines: list[str] = []

    def pump():
        for line in proc.stderr:
            error_lines.append(line)
            print(f"[{case_id}] {line.rstrip()}", flush=True)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    stdout = proc.stdout.read()
    proc.wait()
    reader.join(timeout=5)
    (work / "stdout.json").write_text(stdout or "", encoding="utf-8")
    (work / "stderr.log").write_text("".join(error_lines), encoding="utf-8")
    result = {}
    try:
        result = json.loads(stdout[stdout.find("{"):])
    except ValueError:
        result = {"raw_stdout": (stdout or "")[-2000:]}
    summary = {
        "case": case_id, "name": case["用例名称"], "exit_code": proc.returncode,
        "status": result.get("status"), "success": (result.get("result") or {}).get("success"),
        "steps": (result.get("result") or {}).get("steps"),
        "termination_reason": (result.get("result") or {}).get("termination_reason"),
        "answer": (result.get("result") or {}).get("answer"),
        "duration_s": round(time.time() - started, 1),
        "output_dir": str(output),
        "output_files": sorted(p.name for p in output.glob("*")) if output.is_dir() else [],
        "expected_files": expected,
    }
    summary["missing_files"] = sorted(set(summary["expected_files"]) - set(summary["output_files"]))
    # 不做任何确定性兜底：结果必须反映 Agent 真实能力。
    # 浏览器可能把下载放进 output 下的日期子目录；按文件名唯一匹配。
    resolved, still_missing = [], []
    for name in summary["expected_files"]:
        if name in summary["output_files"]:
            resolved.append(name)
            continue
        found = [item for item in output.rglob(name) if item.is_file()] if output.is_dir() else []
        if len(found) == 1:
            resolved.append(str(found[0]))
        else:
            still_missing.append(name)
    summary["resolved_files"] = resolved
    summary["missing_files"] = still_missing
    summary["artifacts_ok"] = not still_missing
    (work / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser()
    parser.add_argument("case_ids", nargs="*")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--max-steps", type=int, default=20)
    parser.add_argument("--wait", type=int, default=900)
    parser.add_argument("--runner", choices=("python", "exe"), default="python",
                        help="python=直接用源码跑（快，推荐验证）；exe=用打包后的程序")
    parser.add_argument("--jobs", type=int, default=1,
                        help="并发数：>1 时每任务独立 home/浏览器端口并行执行")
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
    if args.runner == "exe" and not EXE.is_file():
        parser.error(f"找不到 {EXE}，请先打包")

    summaries = []
    OUT_ROOT.mkdir(exist_ok=True)
    if args.jobs > 1:
        # 并发：每 slot 独立 home/浏览器端口（与 MCP WorkerPool 同构）。
        base_home = Path(os.environ.get("GUI_AGENT_HOME") or
                         os.path.join(os.environ.get("LOCALAPPDATA", ""), "GuiAgent"))
        base_port = int(os.environ.get("GUI_AGENT_BROWSER_PORT") or 9340)
        job_homes = [prepare_job_home(i, base_home) for i in range(args.jobs)]
        slot_lock = threading.Lock()
        free_slots = list(range(args.jobs))
        summary_lock = threading.Lock()

        def run_parallel(case):
            with slot_lock:
                slot = free_slots.pop(0) if free_slots else 0
            try:
                return run_case(case, max_steps=args.max_steps, wait_s=args.wait,
                                settings=args.settings, runner=args.runner,
                                env_extra={"GUI_AGENT_HOME": str(job_homes[slot]),
                                           "GUI_AGENT_BROWSER_PORT": str(base_port + slot)})
            except Exception as exc:  # noqa: BLE001
                return {"case": case.get("用例编号"), "name": case.get("用例名称"),
                        "error": f"{type(exc).__name__}: {exc}"}
            finally:
                with slot_lock:
                    free_slots.append(slot)

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for summary in pool.map(run_parallel, selected):
                with summary_lock:
                    summaries.append(summary)
                    (OUT_ROOT / "summary.json").write_text(
                        json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        for case in selected:
            try:
                summary = run_case(case, max_steps=args.max_steps, wait_s=args.wait,
                                   settings=args.settings, runner=args.runner)
            except Exception as exc:  # noqa: BLE001  单条异常不能中断整批
                summary = {"case": case.get("用例编号"), "name": case.get("用例名称"),
                           "error": f"{type(exc).__name__}: {exc}"}
                print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
            summaries.append(summary)
            (OUT_ROOT / "summary.json").write_text(
                json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(s.get("success") for s in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())
