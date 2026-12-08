# -*- coding: utf-8 -*-
"""本地 wheel（v1.1.2）端到端验证：窗口最大化 + 真实任务。
用 uvx 从本地 wheel 拉起（与线上 uvx 完全同形态，仅 --from 指本地文件）。
"""
import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys = __import__("sys")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

WHEEL = r"D:\gui_agent_EXE\gui_agent\dist\gui_agent-1.1.2-py3-none-any.whl"
INSTRUCTION = "打开 https://w3.huawei.com/next/indexa.html，总结页面主要栏目入口，用中文分点回答"


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost,.huawei.com"
    os.environ["no_proxy"] = "127.0.0.1,localhost,.huawei.com"
    token = json.load(open(os.path.join(
        os.environ["LOCALAPPDATA"], "GuiAgent", "settings.external-test.json"),
        encoding="utf-8"))["BAGENT_DECISION_APIKEY"]
    params = StdioServerParameters(
        command="uvx",
        args=["--from", WHEEL, "gui-agent", "--stdio"],
        env={**os.environ, "BAGENT_DECISION_APIKEY": token})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("[1] 本地 v1.1.2 wheel 拉起 + MCP 握手 OK", flush=True)
            r = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "wait_seconds": 0})
            task_id = r.structured_content["result"]["task_id"]
            print(f"[2] 任务提交 {task_id}（观察浏览器窗口是否最大化）", flush=True)
            deadline = time.time() + 400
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
            return 0 if final.get("status") == "succeeded" else 1


raise SystemExit(asyncio.run(main()))
