#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网关真实链路验证：HW 头 + 双 api 前缀（网关测试工具同形态）。"""
import os
import subprocess
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
GW = "https://apigw-dgg-b0.huawei.com/api/api/GUIAgent"
HEADERS = {
    "X-HW-APPKEY": "QgPFBtBtU88m2dzBSfZglg==",
    "X-HW-ID": "S00000000000000000000000000002638",
}

os.environ["NO_PROXY"] = "127.0.0.1,localhost,.huawei.com"
os.environ["no_proxy"] = "127.0.0.1,localhost,.huawei.com"


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.read()


# 1) 索引页
code, page = get(GW + "/release/indexall")
print("1. index:", code, "bytes:", len(page))
assert code == 200 and b"gui_agent-1.1.1" in page

# 2) HEAD 下载（uv 前置探测）
req = urllib.request.Request(GW + "/release/download/gui_agent-1.1.1-py3-none-any.whl",
                             headers=HEADERS, method="HEAD")
with urllib.request.urlopen(req, timeout=60) as r:
    print("2. HEAD:", r.status, "size:", r.headers.get("Content-Length"))
    assert r.status == 200

# 3) 完整下载 + 校验
code, data = get(GW + "/release/download/gui_agent-1.1.1-py3-none-any.whl")
import hashlib
print("3. download:", code, "bytes:", len(data), "sha:", hashlib.sha256(data).hexdigest()[:16])
assert len(data) == 611049

# 4) 索引里的链接前缀与网关路径对齐性（链接是 /api/GUIAgent/...，
#    用户走 /api/api/GUIAgent——差一层。检查 uv 是否能跟随）
print("4. 索引链接: /api/GUIAgent/release/download/...（单 api 前缀）")
print("   用户访问: /api/api/GUIAgent/...（双 api 前缀）→ 链接拼回会少一层 api")
print("GATEWAY LINK OK（HW头形态），但链接前缀与访问前缀不一致——需要后端适配或网关改路由")
