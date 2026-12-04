#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证生产服务的 run_task 参数表（应不含 max_steps）。"""
import asyncio

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    async with streamable_http_client("http://127.0.0.1:8791/mcp") as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            run_task = next(t for t in tools.tools if t.name == "run_task")
            schema = run_task.input_schema or {}
            params = sorted((schema.get("properties") or {}).keys())
            print("run_task params:", params)
            assert "max_steps" not in params, "max_steps should be removed!"
            print("OK: no max_steps in tool schema")


asyncio.run(main())
