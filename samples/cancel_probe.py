# -*- coding: utf-8 -*-
"""并发修复 E2E：长任务取消（>5s 窗口）+ 验收文件冲突拒绝。"""
import asyncio
import os
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = "http://127.0.0.1:8791/mcp"
OUT = r"D:\gui_agent_EXE\gui_agent\samples\browser-003\output"


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    async with streamable_http_client(URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # ---- 1) 冲突拒绝：与排队/运行任务重叠的 expected_files ----
            long_task = await session.call_tool("run_task", {
                "instruction": "打开 https://wiki.huawei.com/domains/19742/wiki/127440/WIKI2026102613523192，"
                               "导出 md 文件保存到 " + OUT + " 目录",
                "max_steps": 40, "wait_seconds": 0,
                "expected_files": [OUT + r"\vLLM-Benchmark测试.md"],
                "output_dir": OUT})
            task_id = long_task.structured_content["result"]["task_id"]
            print("long task:", task_id, flush=True)
            await asyncio.sleep(2)

            try:
                dup = await session.call_tool("run_task", {
                    "instruction": "同样的导出任务",
                    "expected_files": [OUT + r"\vLLM-Benchmark测试.md"],
                    "output_dir": OUT})
                print("OVERLAP NOT REJECTED (BAD):",
                      dup.structured_content["result"].get("task_id"), flush=True)
            except Exception as exc:
                print("OVERLAP REJECTED (GOOD):", str(exc)[:160], flush=True)

            # ---- 2) 25 秒后取消（旧实现的 5 秒窗口之外）----
            await asyncio.sleep(25)
            t_cancel = time.time()
            cancel = await session.call_tool("cancel_task", {"task_id": task_id})
            print("cancel:", cancel.structured_content["result"], flush=True)

            deadline = time.time() + 60
            status = None
            while time.time() < deadline:
                r = await session.call_tool("get_task", {"task_id": task_id})
                status = r.structured_content["result"]["status"]
                if status in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(2)
            took = time.time() - t_cancel
            print(f"final status: {status} (reached {took:.1f}s after cancel)", flush=True)
            if status == "cancelled" and took < 30:
                print("CANCEL E2E: PASS（进程树被及时结束）", flush=True)
            elif status == "succeeded":
                print("CANCEL E2E: 任务在取消前已完成（重跑可复现）", flush=True)
            else:
                print("CANCEL E2E: FAIL", flush=True)


asyncio.run(main())
