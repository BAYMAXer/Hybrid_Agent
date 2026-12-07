# -*- coding: utf-8 -*-
"""通过 uvx 拉起的 stdio 实例跑全部 16 条用例（外部消费者真实形态）。

与 mcp_run_cases.py 同逻辑，差别只在传输：一个 uvx stdio 实例跑完全部用例
（模拟外部 agent 平台持有单条 MCP 连接连续提交）。
聚合结果写 samples/uvx-summary.json。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
GIT_REF = "git+http://10.170.31.148:8005/GZR/gui_agent.git@v1.1.1"
PER_TASK_WAIT_S = 1500


def expected_names(case) -> list:
    raw = str(case.get("参考答案文件列表") or "")
    names = [line.strip().removeprefix("[文件]").strip()
             for line in raw.splitlines() if line.strip()]
    if "删除压缩包" in str(case.get("任务提示词（prompt.txt）") or ""):
        names = [n for n in names if not n.lower().endswith(".zip")]
    return names


def token_stats(event_path: str) -> dict:
    stats = {"input_tokens": 0, "output_tokens": 0, "model_calls": 0, "model": ""}
    path = Path(event_path)
    if not path.is_file():
        return stats
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event_type") != "model_call":
            continue
        call = event.get("call") or {}
        usage = call.get("usage") or {}
        stats["input_tokens"] += int(usage.get("input_tokens") or 0)
        stats["output_tokens"] += int(usage.get("output_tokens") or 0)
        stats["model_calls"] += 1
        stats["model"] = call.get("model") or stats["model"]
    return stats


async def run_case(session, case, progress) -> dict:
    case_id = case["用例编号"]
    out = ROOT / "samples" / case_id / "output"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    instruction = case["任务提示词（prompt.txt）"].replace("@输出结果", str(out))
    instruction = re.sub(r"[A-Za-z]:\\[^，。\n]*?samples\\browser-\d+\\output",
                         lambda _m: str(out), instruction)
    names = expected_names(case)
    expected = [str(out / n) for n in names]
    started = time.time()
    print(f"\n===== {case_id} {case['用例名称']} [uvx] =====", flush=True)
    result = await session.call_tool("run_task", {
        "instruction": instruction, "wait_seconds": 240,
        "expected_files": expected, "output_dir": str(out)})
    data = (result.structured_content or {}).get("result") or {}
    task_id = data.get("task_id")
    waited = 240
    while task_id and data.get("status") not in ("succeeded", "failed", "cancelled"):
        if waited >= PER_TASK_WAIT_S:
            await session.call_tool("cancel_task", {"task_id": task_id})
            break
        result = await session.call_tool("wait_task",
                                         {"task_id": task_id, "timeout_seconds": 240})
        data = (result.structured_content or {}).get("result") or {}
        waited += 240
    inner = data.get("result") or {}
    stats = token_stats(inner.get("event_path") or "")
    files = sorted(p.name for p in out.glob("*")) if out.is_dir() else []
    missing = [n for n in names if n not in files and not list(out.rglob(n))]
    summary = {
        "case": case_id, "name": case["用例名称"],
        "exit_code": 0 if data.get("status") == "succeeded" else 1,
        "status": data.get("status"), "success": inner.get("success"),
        "steps": inner.get("steps"), "termination_reason": inner.get("termination_reason"),
        "answer": inner.get("answer") or "", "task_id": task_id,
        "duration_s": round(time.time() - started, 1),
        "output_dir": str(out), "output_files": files,
        "expected_files": names, "missing_files": missing,
        "resolved_files": inner.get("resolved_files") or [],
        "artifacts_ok": not missing,
        "input_tokens": stats["input_tokens"],
        "output_tokens": stats["output_tokens"],
        "model_calls": stats["model_calls"],
        "model": stats["model"],
        "runner": "uvx",
    }
    (ROOT / "samples" / case_id / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    progress.append(summary)
    (ROOT / "samples" / "uvx-summary.json").write_text(
        json.dumps(progress, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{case_id} -> {summary['status']} steps={summary['steps']} "
          f"duration={summary['duration_s']}s missing={missing}", flush=True)
    return summary


async def main() -> int:
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    params = StdioServerParameters(
        command="uvx",
        args=["--from", GIT_REF, "gui-agent", "--stdio"],
        env={**os.environ},
    )
    progress = []
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            for case in cases:
                await run_case(session, case, progress)
    passed = sum(1 for s in progress if s["status"] == "succeeded")
    print(f"\nUVX TOTAL: {passed}/{len(progress)}", flush=True)
    return 0 if passed == len(progress) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
