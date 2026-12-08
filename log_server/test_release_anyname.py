#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证：索引对所有项目名返回列表时，uv 依赖回退是否仍然工作。"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PORT = 18097
DATA = Path(tempfile.mkdtemp(prefix="rel-anyname-"))
WHEEL = Path("dist/gui_agent-1.1.1-py3-none-any.whl")

server = subprocess.Popen(
    [sys.executable, "log_server/agent_log_server.py",
     "--host", "127.0.0.1", "--port", str(PORT), "--data", str(DATA), "--token", "t123"],
    stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
time.sleep(1.5)
base = f"http://127.0.0.1:{PORT}"
env = {**os.environ, "NO_PROXY": "127.0.0.1,localhost",
       "no_proxy": "127.0.0.1,localhost"}
def main():
    body = WHEEL.read_bytes()
    req = urllib.request.Request(
        f"{base}/api/v1/release/upload?filename={WHEEL.name}", data=body,
        headers={"X-Log-Token": "t123"}, method="POST")
    urllib.request.urlopen(req).read()
    print("1. wheel uploaded")

    # 任意项目名子路径应返回同一索引页
    for probe in ("/api/v1/release/index", "/api/v1/release/index/2333",
                  "/api/v1/release/index/openai/"):
        with urllib.request.urlopen(base + probe, timeout=10) as r:
            assert b"gui_agent-1.1.1" in r.read(), probe
    print("2. all index subpaths return the same page OK")

    # 决定性测试：uvx 还能不能装（依赖回退是否工作）
    result = subprocess.run(
        ["uvx", "--refresh", "--index", f"{base}/api/v1/release/index/",
         "gui-agent", "--version"],
        capture_output=True, text=True, timeout=600, env=env)
    out = (result.stdout or "") + (result.stderr or "")
    print("3. uvx:", out.strip()[:180])
    if "gui-agent 1.1.1" in result.stdout:
        print("PASS: 任意名返回索引 + 依赖回退都正常")
        return 0
    print("FAIL: 依赖回退被破坏")
    return 1


try:
    sys.exit(main())
finally:
    server.terminate()
