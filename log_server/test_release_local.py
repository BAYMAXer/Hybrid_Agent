#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""干净端口的发布服务全链路测试：上传 → HEAD → latest.whl → uvx 拉取。"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PORT = 18099  # 全新端口，杜绝僵尸服务干扰
DATA = Path(tempfile.mkdtemp(prefix="release-clean-"))
WHEEL = Path("dist/gui_agent-1.1.1-py3-none-any.whl")

server = subprocess.Popen(
    [sys.executable, "log_server/agent_log_server.py",
     "--host", "127.0.0.1", "--port", str(PORT), "--data", str(DATA), "--token", "t123"],
    stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
time.sleep(1.5)
base = f"http://127.0.0.1:{PORT}"
env = {**os.environ, "NO_PROXY": "127.0.0.1,localhost",
       "no_proxy": "127.0.0.1,localhost"}
try:
    # 1) 上传
    body = WHEEL.read_bytes()
    req = urllib.request.Request(
        f"{base}/api/v1/release/upload?filename={WHEEL.name}", data=body,
        headers={"X-Log-Token": "t123"}, method="POST")
    with urllib.request.urlopen(req) as r:
        assert b'"ok": true' in r.read(), "upload failed"
    print("1. upload OK")

    # 2) HEAD（uv 下载前的探测）
    req = urllib.request.Request(f"{base}/api/v1/release/latest.whl", method="HEAD")
    with urllib.request.urlopen(req) as r:
        assert r.status == 200 and r.headers["X-Release-Filename"] == WHEEL.name
        print(f"2. HEAD OK (len={r.headers['Content-Length']})")

    # 3) GET 版本化 URL（uv 的直接要求：文件名必须带版本）
    with urllib.request.urlopen(f"{base}/api/v1/release/download/{WHEEL.name}") as r:
        assert r.read() == body
    print("3. GET versioned download OK")

    # 4) uvx 从版本化 URL 拉取
    result = subprocess.run(
        ["uvx", "--from", f"gui-agent@{base}/api/v1/release/download/{WHEEL.name}",
         "gui-agent", "--version"],
        capture_output=True, text=True, timeout=300, env=env)
    print("4. uvx versioned:", (result.stdout or result.stderr).strip()[:120])
    assert "gui-agent 1.1.1" in result.stdout, "versioned uvx failed"

    # 5) uvx 从 PEP 503 索引解析（用户最终形态：无版本号，永远最新）
    result = subprocess.run(
        ["uvx", "--index", f"{base}/api/v1/release/index/",
         "gui-agent", "--version"],
        capture_output=True, text=True, timeout=300, env=env)
    print("5. uvx index:", (result.stdout or result.stderr).strip()[:150])
    assert "gui-agent 1.1.1" in result.stdout, "index uvx failed"
    print("ALL PASS: 版本化 URL + PEP503 索引（永远最新）全链路可用")
finally:
    server.terminate()
