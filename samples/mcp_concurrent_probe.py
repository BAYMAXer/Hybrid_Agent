# -*- coding: utf-8 -*-
"""并发验证：同时提交 2 个任务，确认并行执行且互不干扰。"""
import asyncio
import json
import os
import shutil
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parent.parent
URL = "http://127.0.0.1:8791/mcp"

CASES = {
    "browser-001": ("打开https://3ms.huawei.com/documents/docinfo/1300181563100520448，"
                    "页面跳转到W3登录页面会自动登录并跳转3ms页面，滚动页面，找到附件并点击文件名称，"
                    "并保存 {out} 目录，完成后关闭浏览器", ["prompt.txt"]),
    "browser-003": ("打开https://wiki.huawei.com/domains/19742/wiki/127440/WIKI2026102613523192，"
                    "页面跳转到W3登录页面会自动登录并跳转wiki页面，点击右上角三个点，点击导出按钮，"
                    "导出md文件保存并解压在 {out} 目录，解压完成后删除压缩包，完成后关闭浏览器",
                    ["vLLM-Benchmark测试.md"]),
}


async def submit(session, case_id):
    instruction, names = CASES[case_id]
    out = ROOT / "samples" / case_id / "output"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    instruction = instruction.replace("{out}", str(out))
    result = await session.call_tool("run_task", {
        "instruction": instruction, "max_steps": 40, "wait_seconds": 0,
        "expected_files": [str(out / n) for n in names], "output_dir": str(out)})
    data = (result.structured_content or {}).get("result") or {}
    return data.get("task_id"), out


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    async with streamable_http_client(URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            t0 = time.time()
            ids = await asyncio.gather(submit(session, "browser-001"),
                                       submit(session, "browser-003"))
            print("submitted:", ids, f"{time.time()-t0:.1f}s", flush=True)
            # 观察并发：两个任务应同时 running
            for i in range(6):
                await asyncio.sleep(4)
                h = await session.call_tool("agent_status", {})
                status = (h.structured_content or {}).get("status") or {}
                running = status.get("queue") or {}
                rt = running.get("running_tasks") or []
                print(f"[{i}] running={len(rt)} "
                      + " ".join(f"{t.get('task_id')}({t.get('elapsed_s', 0):.0f}s)"
                                 for t in rt), flush=True)
            results = {}
            deadline = time.time() + 400
            while time.time() < deadline and len(results) < 2:
                for task_id, _ in ids:
                    if task_id in results:
                        continue
                    r = await session.call_tool("get_task", {"task_id": task_id})
                    data = (r.structured_content or {}).get("result") or r.structured_content
                    if data.get("status") in ("succeeded", "failed", "cancelled"):
                        results[task_id] = data
                await asyncio.sleep(5)
            for task_id, data in results.items():
                inner = data.get("result") or {}
                print(f"\n{task_id}: {data.get('status')} steps={inner.get('steps')} "
                      f"elapsed={data.get('elapsed_s', 0):.0f}s", flush=True)
                print("  answer:", (inner.get("answer") or "")[:120], flush=True)
            ok = sum(1 for d in results.values() if d.get("status") == "succeeded")
            print(f"\nCONCURRENT RESULT: {ok}/{len(results)}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
