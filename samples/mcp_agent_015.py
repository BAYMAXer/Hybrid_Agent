import asyncio
import json
import os
import re
import shutil
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(r"D:\gui_agent_EXE\gui_agent")
URL = "http://127.0.0.1:8791/mcp"


async def main():
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    case = next(c for c in json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
                if c["用例编号"] == "browser-015")
    out = ROOT / "samples" / "browser-015" / "output"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    instruction = case["任务提示词（prompt.txt）"].replace("@输出结果", str(out))
    instruction = re.sub(r"[A-Za-z]:\\[^，。\n]*?samples\\browser-\d+\\output",
                         lambda _m: str(out), instruction)
    expected = [str(out / x.strip()) for x in str(case["参考答案文件列表"]).splitlines() if x.strip()]
    async with streamable_http_client(URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            r = await session.call_tool("run_task", {
                "instruction": instruction, "max_steps": 70, "wait_seconds": 240,
                "expected_files": expected, "output_dir": str(out)})
            data = r.structured_content.get("result") if r.structured_content else None
            print("initial", data.get("status") if data else r.model_dump())
            task_id = data.get("task_id") if data else None
            while task_id and data.get("status") not in ("succeeded", "failed", "cancelled"):
                r = await session.call_tool("wait_task", {"task_id": task_id, "timeout_seconds": 240})
                data = r.structured_content.get("result") if r.structured_content else None
                print("wait", data.get("status") if data else r.model_dump())
            print(json.dumps(data, ensure_ascii=False)[:4000])


if __name__ == "__main__":
    asyncio.run(main())
