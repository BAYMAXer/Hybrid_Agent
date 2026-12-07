#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""外部 uvx 发布链路多维验证（多轮、面向对外交付）。"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INDEX = "http://10.170.31.148:8003/api/v1/release/index/"
BASE = "http://10.170.31.148:8003"
ENV = {**os.environ,
       "NO_PROXY": "127.0.0.1,localhost,.huawei.com,10.170.31.148",
       "no_proxy": "127.0.0.1,localhost,.huawei.com,10.170.31.148"}


def sh(args, timeout=300, env=ENV):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)


def http_get(url, timeout=30, method="GET"):
    req = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def main():
    failures = []

    # ---- 第 1 轮：全新用户模拟（独立干净缓存目录 = 新机器） ----
    print("=== ROUND 1: fresh-machine simulation (empty uv cache) ===", flush=True)
    fresh_cache = tempfile.mkdtemp(prefix="uv-fresh-")
    env1 = {**ENV, "UV_CACHE_DIR": fresh_cache}
    r = sh(["uvx", "--index", INDEX, "gui-agent", "--version"], env=env1, timeout=600)
    out = (r.stdout or "") + (r.stderr or "")
    print("  version:", r.stdout.strip()[:60] or out.strip()[:150])
    if "gui-agent 1.1.1" not in r.stdout:
        failures.append("R1 fresh-machine pull failed")

    # ---- 第 2 轮：重复解析（第二次走缓存，速度一致性） ----
    print("=== ROUND 2: repeat resolution (cache path) ===", flush=True)
    t0 = time.time()
    r = sh(["uvx", "--index", INDEX, "gui-agent", "--version"])
    took = time.time() - t0
    print(f"  version: {r.stdout.strip()[:60]}  took {took:.1f}s")
    if "gui-agent 1.1.1" not in r.stdout:
        failures.append("R2 cached resolution failed")

    # ---- 第 3 轮：强制刷新（--refresh 模拟服务端换新版后的行为） ----
    print("=== ROUND 3: forced re-resolution (--refresh) ===", flush=True)
    r = sh(["uvx", "--refresh", "--index", INDEX, "gui-agent", "--version"], timeout=600)
    print("  version:", r.stdout.strip()[:60])
    if "gui-agent 1.1.1" not in r.stdout:
        failures.append("R3 refresh failed")

    # ---- 第 4 轮：错误路径（404 语义正确性） ----
    print("=== ROUND 4: error paths ===", flush=True)
    code, _ = http_get(BASE + "/api/v1/release/download/no-such.whl")
    print("  missing file ->", code)
    if code != 404:
        failures.append("R4 missing-file not 404")
    code, _ = http_get(BASE + "/api/v1/release/index/openai/")
    print("  non-gui-agent index ->", code)
    if code != 404:
        failures.append("R4 non-gui-agent not 404 (breaks dependency fallback)")
    code, body = http_get(BASE + "/api/v1/release/index/")
    print("  index root ->", code, len(body), "bytes")
    if code != 200 or b"gui_agent" not in body:
        failures.append("R4 index root broken")
    code, _ = http_get(BASE + "/api/v1/release/index/gui-agent/")
    print("  index gui-agent ->", code)
    if code != 200:
        failures.append("R4 project index broken")

    # ---- 第 5 轮：下载完整性与 sha256 ----
    print("=== ROUND 5: download integrity ===", flush=True)
    code, data = http_get(BASE + "/api/v1/release/download/gui_agent-1.1.1-py3-none-any.whl")
    import hashlib
    digest = hashlib.sha256(data).hexdigest()
    print(f"  downloaded {len(data)}B sha256={digest[:16]}...")
    with urllib.request.urlopen(BASE + "/api/v1/release/list") as r:
        listed = json.loads(r.read().decode())["releases"][0]
    if listed.get("sha256") and listed["sha256"] != digest:
        failures.append("R5 sha256 mismatch")
    else:
        print("  sha256 matches list record OK")

    print()
    if failures:
        print("FAILURES:", failures)
        return 1
    print("ALL 5 ROUNDS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
