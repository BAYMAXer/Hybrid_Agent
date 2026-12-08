#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网关混合前缀全链路：索引（双api）→ 链接（单api）→ 下载。
用支持自定义头的 Python HTTP 客户端模拟 uv 的两步流程。"""
import hashlib
import os
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ["NO_PROXY"] = "127.0.0.1,localhost,.huawei.com"
os.environ["no_proxy"] = "127.0.0.1,localhost,.huawei.com"

HEADERS = {
    "X-HW-APPKEY": "QgPFBtBtU88m2dzBSfZglg==",
    "X-HW-ID": "S00000000000000000000000000002638",
}

# 1) 索引（双 api 前缀——当前 indexall 的形态）
req = urllib.request.Request(
    "https://apigw-dgg-b0.huawei.com/api/api/GUIAgent/release/indexall",
    headers=HEADERS)
with urllib.request.urlopen(req, timeout=60) as r:
    page = r.read().decode()
print("1. index (双api): 200,", len(page), "bytes")
assert "gui_agent-1.1.1" in page

# 2) 索引里的链接是 /api/GUIAgent/...（单 api）——正好匹配 download 路由的单 api 形态！
import re
m = re.search(r'href="([^"]+\.whl)"', page)
link = m.group(1)
print("2. 索引链接:", link)

# 3) 下载（单 api 前缀——链接原样拼接网关域名）
req = urllib.request.Request(
    "https://apigw-dgg-b0.huawei.com" + link, headers=HEADERS)
with urllib.request.urlopen(req, timeout=120) as r:
    data = r.read()
print("3. download:", r.status, len(data), "bytes sha:", hashlib.sha256(data).hexdigest()[:16])
assert len(data) == 611049
print("MIXED-PREFIX CHAIN OK: 索引链接前缀与 download 路由天然对齐（都是单api）")
