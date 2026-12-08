#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 --find-links 形态：单文件 URL，不需要网关配子路径通配。"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
PORT = 18096
DATA = Path(tempfile.mkdtemp(prefix="rel-findlinks-"))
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

    # --find-links 指向索引页（uv 扫描页面上的所有 wheel 链接）
    result = subprocess.run(
        ["uvx", "--refresh", "--find-links", f"{base}/api/v1/release/index/",
         "gui-agent", "--version"],
        capture_output=True, text=True, timeout=600, env=env)
    out = (result.stdout or "") + (result.stderr or "")
    print("find-links:", out.strip()[:200])
    return 0 if "gui-agent 1.1.1" in result.stdout else 1


try:
    sys.exit(main())
finally:
    server.terminate()
