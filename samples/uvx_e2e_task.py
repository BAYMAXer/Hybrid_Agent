# -*- coding: utf-8 -*-
"""外部视角完整验证：uvx 拉起 gui-agent → MCP 握手 → 提交真实任务 → 拿到结果。"""
import asyncio
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

GIT_REF = "git+http://10.170.31.148:8005/GZR/gui_agent.git@v1.0.0"
INSTRUCTION = ("打开 https://w3.huawei.com/next/indexa.html，阅读页面内容，"
               "总结这个页面提供了哪些主要信息和栏目入口，用中文分点回答")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    params = StdioServerParameters(
        command="uvx",
        args=["--from", GIT_REF, "gui-agent", "--stdio"],
        env={**os.environ},
    )
    started = time.time()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"[1] uvx 拉起 + MCP 握手 OK（{time.time()-started:.0f}s）", flush=True)
            result = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "max_steps": 30, "wait_seconds": 0})
            task_id = result.structured_content["result"]["task_id"]
            print(f"[2] 任务已提交：{task_id}", flush=True)
            deadline = time.time() + 600
            data = None
            while time.time() < deadline:
                r = await session.call_tool("get_task", {"task_id": task_id})
                data = r.structured_content["result"]
                if data.get("status") in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(5)
            inner = data.get("result") or {}
            answer = inner.get("answer") or ""
            print(f"[3] 任务终态：{data.get('status')}  steps={inner.get('steps')}  "
                  f"reason={inner.get('termination_reason')}  "
                  f"总耗时 {time.time()-started:.0f}s", flush=True)
            with open("samples/uvx_e2e_answer.txt", "w", encoding="utf-8") as f:
                f.write(f"via: uvx {GIT_REF}\nstatus: {data.get('status')}\n")
                f.write(f"steps: {inner.get('steps')}  reason: {inner.get('termination_reason')}\n\n")
                f.write(answer)
            print(f"[4] 答案 {len(answer)} 字符已存 samples/uvx_e2e_answer.txt", flush=True)


asyncio.run(main())
