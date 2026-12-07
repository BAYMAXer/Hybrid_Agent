#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网关透传形态全链路测试：uvx --index 走 /api/GUIAgent/ 前缀。"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PORT = 18098
DATA = Path(tempfile.mkdtemp(prefix="rel-gw-e2e-"))
WHEEL = Path("dist/gui_agent-1.1.1-py3-none-any.whl")
GW = f"http://127.0.0.1:{PORT}/api/GUIAgent"  # 模拟网关前缀

server = subprocess.Popen(
    [sys.executable, "log_server/agent_log_server.py",
     "--host", "127.0.0.1", "--port", str(PORT), "--data", str(DATA), "--token", "t123"],
    stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
time.sleep(1.5)
env = {**os.environ, "NO_PROXY": "127.0.0.1,localhost",
       "no_proxy": "127.0.0.1,localhost"}
try:
    # 上传（走老前缀 = 你本机直连上传的形态）
    body = WHEEL.read_bytes()
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/api/v1/release/upload?filename={WHEEL.name}",
        data=body, headers={"X-Log-Token": "t123"}, method="POST")
    urllib.request.urlopen(req).read()
    print("1. upload OK")

    # uvx 从网关前缀索引拉取（用户最终形态——索引和下载链接全在网关前缀下）
    result = subprocess.run(
        ["uvx", "--index", f"{GW}/release/index/", "gui-agent", "--version"],
        capture_output=True, text=True, timeout=600, env=env)
    print("2. uvx via gateway prefix:", (result.stdout or result.stderr).strip()[:100])
    assert "gui-agent 1.1.1" in result.stdout, "gateway-prefix uvx failed"
    print("ALL PASS: 网关纯透传形态（一条通配路由）全链路可用")
finally:
    server.terminate()
