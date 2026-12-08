# -*- coding: utf-8 -*-
"""形态 A 终验：网关直连 whl 的 uvx 实例跑真实任务。"""
import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys = __import__("sys")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

WHEEL_URL = ("https://knowledge-a-net.his.huawei.com/GUIAgent/release/download/"
             "gui_agent-1.1.1-py3-none-any.whl")
INSTRUCTION = ("打开 https://w3.huawei.com/next/indexa.html，阅读页面内容，"
               "总结这个页面提供了哪些主要信息和栏目入口，用中文分点回答")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost,.huawei.com"
    os.environ["no_proxy"] = "127.0.0.1,localhost,.huawei.com"
    token_path = os.path.join(os.environ["LOCALAPPDATA"], "GuiAgent",
                              "settings.external-test.json")
    token = json.load(open(token_path, encoding="utf-8"))["BAGENT_DECISION_APIKEY"]
    params = StdioServerParameters(
        command="uvx",
        args=["--system-certs", "--from", WHEEL_URL, "gui-agent", "--stdio"],
        env={**os.environ, "BAGENT_DECISION_APIKEY": token})
    started = time.time()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"[1] 网关直连whl拉起 + 握手 OK（{time.time()-started:.0f}s）", flush=True)
            status = await session.call_tool("agent_status", {})
            data = status.structured_content["result"] or status.structured_content
            print(f"[2] config.ready={((data.get('config') or {}).get('ready'))}",
                  flush=True)
            result = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "wait_seconds": 0})
            task_id = result.structured_content["result"]["task_id"]
            deadline = time.time() + 400
            final = None
            while time.time() < deadline:
                r = await session.call_tool("get_task", {"task_id": task_id})
                final = r.structured_content["result"]
                if final.get("status") in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(5)
            inner = final.get("result") or {}
            answer = inner.get("answer") or ""
            print(f"[3] 终态：{final.get('status')} steps={inner.get('steps')} "
                  f"耗时{time.time()-started:.0f}s 答案{len(answer)}字符", flush=True)
            with open("samples/gateway_whl_e2e.txt", "w", encoding="utf-8") as f:
                f.write(f"via: {WHEEL_URL}\n")
                f.write(f"status: {final.get('status')}  steps: {inner.get('steps')}\n\n")
                f.write(answer)
            return 0 if final.get("status") == "succeeded" else 1


raise SystemExit(asyncio.run(main()))
