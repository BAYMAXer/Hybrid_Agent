# -*- coding: utf-8 -*-
"""Jev 证据增强验证：跑一个列表/内容型任务，统计 Jev 判定分布。
对照：昨天同样指令（未增强）的 unknown 率。"""
import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys = __import__("sys")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INSTRUCTION = ("打开 https://w3.huawei.com/next/indexa.html，阅读页面内容，"
               "总结这个页面提供了哪些主要信息和栏目入口，用中文分点回答。"
               "列出页面「常用场景」区块的全部入口名称（逐项核对数量）")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost,.huawei.com"
    os.environ["no_proxy"] = "127.0.0.1,localhost,.huawei.com"
    token = json.load(open(os.path.join(
        os.environ["LOCALAPPDATA"], "GuiAgent", "settings.external-test.json"),
        encoding="utf-8"))["BAGENT_DECISION_APIKEY"]
    params = StdioServerParameters(
        command="python", args=["-m", "hybrid_agent.exe_main", "--stdio"],
        env={**os.environ, "BAGENT_DECISION_APIKEY": token},
        cwd=r"D:\gui_agent_EXE\gui_agent")
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("[1] 本地源码（含 page_text 增强）拉起 OK", flush=True)
            r = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "wait_seconds": 0})
            task_id = r.structured_content["result"]["task_id"]
            print(f"[2] 任务 {task_id}", flush=True)
            deadline = time.time() + 500
            final = None
            while time.time() < deadline:
                rr = await session.call_tool("get_task", {"task_id": task_id})
                final = rr.structured_content["result"]
                if final.get("status") in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(5)
            inner = final.get("result") or {}
            print(f"[3] 终态 {final.get('status')} steps={inner.get('steps')} "
                  f"answer={len(inner.get('answer') or '')}字符", flush=True)
            print(f"TASK_ID_FOR_ANALYSIS: {task_id}", flush=True)
            return 0 if final.get("status") == "succeeded" else 1


raise SystemExit(asyncio.run(main()))
