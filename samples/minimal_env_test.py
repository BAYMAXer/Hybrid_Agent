# -*- coding: utf-8 -*-
"""最简外部配置验证：只有三个决策 env 值、无任何 settings 文件，跑真实任务。"""
import asyncio
import json
import os
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

GIT_REF = "git+http://10.170.31.148:8005/GZR/gui_agent.git@dev_exe"
# token 从用户已填的测试文件运行时读取，不硬编码进脚本
TEST_SETTINGS = os.path.join(os.environ["LOCALAPPDATA"], "GuiAgent",
                             "settings.external-test.json")
INSTRUCTION = ("打开 https://w3.huawei.com/next/indexa.html，阅读页面内容，"
               "总结这个页面提供了哪些主要信息和栏目入口，用中文分点回答")


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    token = json.load(open(TEST_SETTINGS, encoding="utf-8"))["BAGENT_DECISION_APIKEY"]
    env = {**os.environ,
           # 故意指向不存在的文件：证明完全不需要 settings.json
           "GUI_AGENT_SETTINGS": os.path.join(os.environ["TEMP"], "no-such-file.json"),
           # 外部用户唯一要配的三个值
           "BAGENT_DECISION_URL": "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages",
           "BAGENT_DECISION_MODEL": "common",
           "BAGENT_DECISION_APIKEY": token}
    params = StdioServerParameters(
        command="uvx", args=["--from", GIT_REF, "gui-agent", "--stdio"], env=env)
    started = time.time()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"[1] uvx 拉起 + 握手 OK（{time.time()-started:.0f}s）", flush=True)
            status = await session.call_tool("agent_status", {})
            data = status.structured_content["result"] or status.structured_content
            config = data.get("config") or {}
            print(f"[2] config.ready={config.get('ready')} "
                  f"grounding.url={((config.get('grounding') or {}).get('url'))}",
                  flush=True)
            if not config.get("ready"):
                print("    errors:", config.get("errors"), flush=True)
                return
            result = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "max_steps": 30, "wait_seconds": 0})
            task_id = result.structured_content["result"]["task_id"]
            print(f"[3] 任务提交：{task_id}", flush=True)
            deadline = time.time() + 600
            final = None
            while time.time() < deadline:
                r = await session.call_tool("get_task", {"task_id": task_id})
                final = r.structured_content["result"]
                if final.get("status") in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(5)
            inner = final.get("result") or {}
            print(f"[4] 终态：{final.get('status')} steps={inner.get('steps')} "
                  f"reason={inner.get('termination_reason')} 耗时{time.time()-started:.0f}s",
                  flush=True)
            print(f"[5] 答案 {len(inner.get('answer') or '')} 字符", flush=True)


asyncio.run(main())
