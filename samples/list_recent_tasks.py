#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""列出服务最近任务，找最新的失败任务并展示细节。"""
import asyncio
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    async with streamable_http_client("http://127.0.0.1:8791/mcp") as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("list_tasks", {"limit": 10})
            data = result.structured_content["result"]
            for t in data.get("tasks", []):
                inner = t.get("result") or {}
                print(f"{t['task_id']}  {t['status']:10} steps={inner.get('steps')} "
                      f"reason={inner.get('termination_reason')}  "
                      f"expected={t.get('expected_files')}  out={t.get('output_dir')}")
                print(f"   instruction: {(t.get('instruction') or '')[:100]}")


asyncio.run(main())
