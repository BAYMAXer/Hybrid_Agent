# -*- coding: utf-8 -*-
"""模拟外部用户：MCP stdio 客户端通过 uvx 拉起 gui-agent 并完成握手。"""
import asyncio
import os

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

GIT_REF = "git+http://10.170.31.148:8005/GZR/gui_agent.git@dev_exe"


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    # 这就是外部用户 MCP 配置里的 command/args
    params = StdioServerParameters(
        command="uvx",
        args=["--from", GIT_REF, "gui-agent", "--stdio"],
        env={**os.environ},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            print("HANDSHAKE OK, tools:", len(names))
            print(" ", ", ".join(names))
            status = await session.call_tool("agent_status", {})
            data = status.structured_content["result"] or status.structured_content
            print("agent_status ok:", data.get("ok"), " version:", data.get("version"))
            print("config ready:", (data.get("config") or {}).get("ready"))


asyncio.run(main())
