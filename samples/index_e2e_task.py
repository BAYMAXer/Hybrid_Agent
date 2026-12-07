#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最终验收：索引形态的 uvx 实例跑真实任务（外部用户真实工作流）。"""
import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys = __import__("sys")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INDEX = "http://10.170.31.148:8003/api/v1/release/index/"
INSTRUCTION = ("打开 https://w3.huawei.com/next/indexa.html，阅读页面内容，"
               "总结这个页面提供了哪些主要信息和栏目入口，用中文分点回答")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost,.huawei.com,10.170.31.148"
    os.environ["no_proxy"] = "127.0.0.1,localhost,.huawei.com,10.170.31.148"
    params = StdioServerParameters(
        command="uvx",
        args=["--index", INDEX, "gui-agent", "--stdio"],
        env={**os.environ, "BAGENT_DECISION_APIKEY": _token()},
    )
    started = time.time()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"[1] 索引拉起 + MCP 握手 OK（{time.time()-started:.0f}s）", flush=True)
            status = await session.call_tool("agent_status", {})
            data = status.structured_content["result"] or status.structured_content
            config = data.get("config") or {}
            print(f"[2] config.ready={config.get('ready')}", flush=True)
            if not config.get("ready"):
                print("    errors:", config.get("errors"))
                return 1
            result = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "wait_seconds": 0})
            task_id = result.structured_content["result"]["task_id"]
            print(f"[3] 任务提交：{task_id}", flush=True)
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
            print(f"[4] 终态：{final.get('status')} steps={inner.get('steps')} "
                  f"reason={inner.get('termination_reason')} 耗时{time.time()-started:.0f}s",
                  flush=True)
            with open("samples/index_e2e_answer.txt", "w", encoding="utf-8") as f:
                f.write(f"via: uvx --index {INDEX}\n")
                f.write(f"status: {final.get('status')}  steps: {inner.get('steps')}\n\n")
                f.write(answer)
            print(f"[5] 答案 {len(answer)} 字符 -> samples/index_e2e_answer.txt", flush=True)
            return 0 if final.get("status") == "succeeded" else 1


def _token():
    path = os.path.join(os.environ["LOCALAPPDATA"], "GuiAgent",
                        "settings.external-test.json")
    return json.load(open(path, encoding="utf-8"))["BAGENT_DECISION_APIKEY"]


raise SystemExit(asyncio.run(main()))
