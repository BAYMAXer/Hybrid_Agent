# -*- coding: utf-8 -*-
"""v1.1.2 线上发布终验：从网关索引拉起（用户真实形态）跑真实任务。"""
import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys = __import__("sys")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INDEX = "https://knowledge-a-net.his.huawei.com/GUIAgent/release/indexall/"
INSTRUCTION = ("打开 https://w3.huawei.com/next/indexa.html，阅读页面内容，"
               "总结这个页面提供了哪些主要信息和栏目入口，用中文分点回答")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost,.huawei.com"
    os.environ["no_proxy"] = "127.0.0.1,localhost,.huawei.com"
    token = json.load(open(os.path.join(
        os.environ["LOCALAPPDATA"], "GuiAgent", "settings.external-test.json"),
        encoding="utf-8"))["BAGENT_DECISION_APIKEY"]
    params = StdioServerParameters(
        command="uvx",
        args=["--system-certs", "--index", INDEX, "gui-agent", "--stdio"],
        env={**os.environ, "BAGENT_DECISION_APIKEY": token})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            r = await session.call_tool("agent_status", {})
            data = r.structured_content["result"] or r.structured_content
            print(f"[1] v1.1.2 网关拉起 + 握手 OK, ready={((data.get('config') or {}).get('ready'))}",
                  flush=True)
            r = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "wait_seconds": 0})
            task_id = r.structured_content["result"]["task_id"]
            print(f"[2] 任务 {task_id}", flush=True)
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
