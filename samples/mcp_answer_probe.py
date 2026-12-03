import asyncio
import json
import os
import shutil
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(r"D:\gui_agent_EXE\gui_agent")
URL = "http://127.0.0.1:8791/mcp"
OUT = ROOT / "samples" / "browser-001" / "output"
EXPECTED = [str(OUT / "prompt.txt")]
INSTRUCTION = (
    "打开https://3ms.huawei.com/documents/docinfo/1300181563100520448，"
    "页面跳转到W3登录页面会自动登录并跳转3ms页面，滚动页面，找到附件并点击文件名称，"
    f"并保存 {OUT} 目录，完成后关闭浏览器"
)


async def main():
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    async with streamable_http_client(URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("run_task", {
                "instruction": INSTRUCTION,
                "max_steps": 15,
                "wait_seconds": 240,
                "expected_files": EXPECTED,
                "output_dir": str(OUT),
            })
            data = result.structured_content.get("result") if result.structured_content else None
            print("STATUS:", data.get("status"))
            print("TERMINATION:", data.get("result", {}).get("termination_reason"))
            print("ANSWER:", data.get("result", {}).get("answer"))
            print("RESOLVED:", data.get("result", {}).get("resolved_files"))


if __name__ == "__main__":
    asyncio.run(main())
