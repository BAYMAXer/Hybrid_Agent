#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 6/7 轮：升级流程与并发下载验证。"""
import concurrent.futures
import json
import os
import subprocess
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INDEX = "http://10.170.31.148:8003/api/v1/release/index/"
BASE = "http://10.170.31.148:8003"
TOKEN = "bb04152fb8a42e9aec97a5d099740b986384425f4599379e"
ENV = {**os.environ,
       "NO_PROXY": "127.0.0.1,localhost,.huawei.com,10.170.31.148",
       "no_proxy": "127.0.0.1,localhost,.huawei.com,10.170.31.148"}


def main():
    failures = []

    # ---- ROUND 6: 升级流程（重传同版本 wheel，用户端 --refresh 应无感切换） ----
    print("=== ROUND 6: release update flow ===", flush=True)
    wheel = "dist/gui_agent-1.1.1-py3-none-any.whl"
    body = open(wheel, "rb").read()
    req = urllib.request.Request(
        BASE + "/api/v1/release/upload?filename=gui_agent-1.1.1-py3-none-any.whl",
        data=body, headers={"X-Log-Token": TOKEN}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        result = json.loads(r.read().decode())
    print("  re-upload:", result.get("ok"), "bytes:", result.get("bytes"))
    if not result.get("ok"):
        failures.append("R6 re-upload failed")
    r = subprocess.run(["uvx", "--refresh", "--index", INDEX, "gui-agent", "--version"],
                       capture_output=True, text=True, timeout=600, env=ENV)
    print("  after update, user pull:", r.stdout.strip()[:50])
    if "gui-agent 1.1.1" not in r.stdout:
        failures.append("R6 post-update pull failed")

    # ---- ROUND 7: 并发下载（多客户端同时拉） ----
    print("=== ROUND 7: concurrent downloads ===", flush=True)
    url = BASE + "/api/v1/release/download/gui_agent-1.1.1-py3-none-any.whl"

    def fetch(_):
        with urllib.request.urlopen(url, timeout=60) as r:
            return len(r.read())

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        sizes = list(pool.map(fetch, range(6)))
    print("  6 concurrent downloads:", sizes)
    if any(s != 611049 for s in sizes):
        failures.append("R7 concurrent download size mismatch")

    # ---- ROUND 8: 上传鉴权（无 token 必须拒绝） ----
    print("=== ROUND 8: upload auth ===", flush=True)
    try:
        req = urllib.request.Request(
            BASE + "/api/v1/release/upload?filename=x.whl", data=b"x", method="POST")
        urllib.request.urlopen(req, timeout=15)
        failures.append("R8 upload without token accepted!")
        print("  BAD: accepted without token")
    except urllib.error.HTTPError as exc:
        print("  rejected without token:", exc.code)

    print()
    if failures:
        print("FAILURES:", failures)
        return 1
    print("ROUNDS 6-8 PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
