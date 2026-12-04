# -*- coding: utf-8 -*-
"""重放东利失败的调用：只有 instruction + output_dir，无 expected_files。"""
import asyncio
import os
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

INSTRUCTION = ("打开 https://wiki.huawei.com/domains/19742/wiki/127440/WIKI2026102613523192 。"
               "页面可能会跳转到 W3 登录页，会自动登录并跳回 wiki 页面；请等待登录与跳转完成、"
               "页面完全加载。然后在页面右上角找到三个点（⋮ / ⋯ 更多菜单）图标并点击它，"
               "在弹出菜单中选择「Word格式」，再点击「导出」按钮。等待导出完成、Word 文件下载完成。"
               "最后关闭浏览器。")
OUTPUT_DIR = r"D:\gui_agent_EXE\gui_agent\samples\browser-004\output"


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    async with streamable_http_client("http://127.0.0.1:8791/mcp") as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("run_task", {
                "instruction": INSTRUCTION, "wait_seconds": 0,
                "output_dir": OUTPUT_DIR})
            task_id = result.structured_content["result"]["task_id"]
            print("task:", task_id, flush=True)
            deadline = time.time() + 600
            final = None
            while time.time() < deadline:
                r = await session.call_tool("get_task", {"task_id": task_id})
                final = r.structured_content["result"]
                if final.get("status") in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(5)
            inner = final.get("result") or {}
            print("status:", final.get("status"))
            print("termination:", inner.get("termination_reason"))
            print("steps:", inner.get("steps"))
            with open("samples/replay_answer.txt", "w", encoding="utf-8") as f:
                f.write(str(inner.get("answer") or ""))
            print("answer ->", "samples/replay_answer.txt")


asyncio.run(main())
