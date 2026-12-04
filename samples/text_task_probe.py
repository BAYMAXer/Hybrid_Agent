# -*- coding: utf-8 -*-
"""文字产出任务探针：无 expected_files，观察完成判定与答案质量。"""
import asyncio
import os
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = "http://127.0.0.1:8791/mcp"


async def run_text_task(session, instruction, label, poll_s=600):
    print(f"\n===== {label} =====")
    print("instruction:", instruction[:120], flush=True)
    started = time.time()
    result = await session.call_tool("run_task", {
        "instruction": instruction, "max_steps": 30, "wait_seconds": 0})
    task_id = result.structured_content["result"]["task_id"]
    print("task_id:", task_id, flush=True)
    deadline = time.time() + poll_s
    data = None
    while time.time() < deadline:
        r = await session.call_tool("get_task", {"task_id": task_id})
        data = r.structured_content["result"]
        if data.get("status") in ("succeeded", "failed", "cancelled"):
            break
        await asyncio.sleep(5)
    inner = data.get("result") or {}
    print(f"status: {data.get('status')}  steps: {inner.get('steps')}  "
          f"elapsed: {time.time()-started:.0f}s", flush=True)
    print("termination_reason:", inner.get("termination_reason"), flush=True)
    verification = inner.get("verification") or {}
    print("verification:", verification, flush=True)
    answer = inner.get("answer") or ""
    print(f"answer ({len(answer)} chars) -> probe_answer_latest.txt", flush=True)
    with open("samples/probe_answer_latest.txt", "w", encoding="utf-8") as f:
        f.write(f"label: {label}\nstatus: {data.get('status')}\n")
        f.write(f"termination: {inner.get('termination_reason')}\n")
        f.write(f"verification: {verification}\n\n")
        f.write(answer)
    return data


async def main():
    tasks = []
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    async with streamable_http_client(URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            # 探针 2：内容理解型——总结一篇 wiki 文档的核心内容
            await run_text_task(
                session,
                "打开 https://wiki.huawei.com/domains/19742/wiki/127440/WIKI2026102613523192，"
                "通读这篇文档，总结它的核心内容：主题是什么、关键结论或数据有哪些、"
                "适合什么读者。用中文分点回答，不要下载任何文件",
                "PROBE-2 长文内容总结")


asyncio.run(main())
