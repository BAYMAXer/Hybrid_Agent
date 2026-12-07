#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""部署 release 服务到 148：上传 agent_log_server.py → 重启 → 全链路验证。"""
import json
import os
import sys
import time
import urllib.request

import paramiko

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HOST, USER, PASSWORD = "10.170.31.148", "root", os.environ["LOG_SSH_PW"]
LOCAL = "log_server/agent_log_server.py"
REMOTE = "/data/gui_agent_logs/server/agent_log_server.py"
WHEEL = "dist/gui_agent-1.1.1-py3-none-any.whl"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=15, allow_agent=False, look_for_keys=False)
try:
    # 1) 备份 + 上传
    _, out, _ = client.exec_command("cp %s %s.bak-%s" % (REMOTE, REMOTE, time.strftime("%Y%m%d-%H%M%S")))
    out.channel.recv_exit_status()
    sftp = client.open_sftp()
    sftp.put(LOCAL, REMOTE)
    sftp.close()
    print("1. uploaded agent_log_server.py")

    # 2) 重启服务
    _, out, err = client.exec_command("systemctl restart gui-agent-logs && sleep 2 && systemctl is-active gui-agent-logs")
    print("2. service:", out.read().decode().strip())

    # 3) 健康检查（新版本号 2.1.0）
    with urllib.request.urlopen("http://10.170.31.148:8003/api/v1/health", timeout=10) as r:
        health = json.loads(r.read().decode())
    print("3. health:", health)
    assert health.get("version") == "2.1.0", "version not updated!"

    # 4) 上传当前 wheel（用日志网关 token）
    body = open(WHEEL, "rb").read()
    req = urllib.request.Request(
        "http://10.170.31.148:8003/api/v1/release/upload?filename=" + os.path.basename(WHEEL),
        data=body, headers={"X-Log-Token": "bb04152fb8a42e9aec97a5d099740b986384425f4599379e"},
        method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        print("4. wheel uploaded:", json.loads(r.read().decode()))

    # 5) 索引 + 下载验证
    with urllib.request.urlopen("http://10.170.31.148:8003/api/v1/release/index/gui-agent/", timeout=10) as r:
        page = r.read().decode()
    assert "gui_agent-1.1.1" in page, "index missing wheel"
    print("5. index OK (wheel listed)")
    with urllib.request.urlopen(
            "http://10.170.31.148:8003/api/v1/release/download/" + os.path.basename(WHEEL),
            timeout=30) as r:
        assert r.read() == body
    print("6. download OK (bytes match)")
    print("DEPLOY COMPLETE: release service live on 148:8003")
finally:
    client.close()
