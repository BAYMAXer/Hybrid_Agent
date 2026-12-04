# -*- coding: utf-8 -*-
"""完整外部体验模拟：东利视角——settings.external-test.json + uvx + 真实任务。"""
import asyncio
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

GIT_REF = "git+http://10.170.31.148:8005/GZR/gui_agent.git@dev_exe"
SETTINGS = os.path.join(os.environ["LOCALAPPDATA"], "GuiAgent", "settings.external-test.json")
INSTRUCTION = ("打开 https://w3.huawei.com/next/indexa.html，阅读页面内容，"
               "总结这个页面提供了哪些主要信息和栏目入口，用中文分点回答")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    env = {**os.environ, "GUI_AGENT_SETTINGS": SETTINGS}
    params = StdioServerParameters(
        command="uvx",
        args=["--from", GIT_REF, "gui-agent", "--stdio"],
        env=env,
    )
    started = time.time()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"[1] uvx 拉起 + MCP 握手 OK（{time.time()-started:.0f}s）", flush=True)
            status = await session.call_tool("agent_status", {})
            data = status.structured_content["result"] or status.structured_content
            config = data.get("config") or {}
            print(f"[2] agent_status: ok={data.get('ok')} config.ready={config.get('ready')} "
                  f"decision.auth={((config.get('decision') or {}).get('auth'))}", flush=True)
            if not config.get("ready"):
                print("    config.errors:", config.get("errors"), flush=True)
                return
            result = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "max_steps": 30, "wait_seconds": 0})
            task_id = result.structured_content["result"]["task_id"]
            print(f"[3] 任务已提交：{task_id}", flush=True)
            deadline = time.time() + 600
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
                  f"reason={inner.get('termination_reason')} 耗时{time.time()-started:.0f}s", flush=True)
            with open("samples/external_sim_answer.txt", "w", encoding="utf-8") as f:
                f.write(f"via: uvx {GIT_REF}\nsettings: {SETTINGS}\n")
                f.write(f"status: {final.get('status')}  steps: {inner.get('steps')}\n\n")
                f.write(answer)
            print(f"[5] 答案 {len(answer)} 字符 -> samples/external_sim_answer.txt", flush=True)


asyncio.run(main())
