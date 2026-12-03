#!/usr/bin/env python3
"""把日志服务部署到中心服务器（开发机使用，依赖 paramiko）。

上传 agent_log_server.py / dashboard.html / viewer.html，备份远端旧文件，重启 systemd 服务并做健康检查。

    python log_server/deploy.py --host 10.170.31.148 --user root \
        --password "$env:GUI_AGENT_LOG_SSH_PASSWORD"

密码也可以通过环境变量 GUI_AGENT_LOG_SSH_PASSWORD 提供，避免出现在命令历史里。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Iterable

LOCAL_FILES = ("agent_log_server.py", "dashboard.html", "viewer.html")


def _connect(host: str, port: int, user: str, password: str):
    try:
        import paramiko  # type: ignore
    except ImportError:
        raise SystemExit("需要 paramiko：pip install paramiko")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, port, user, password, timeout=15, allow_agent=False,
                   look_for_keys=False)
    return client


def _run(client, command: str, timeout: int = 60) -> str:
    stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print(err.strip(), file=sys.stderr)
    return out


def deploy(host: str, port: int, user: str, password: str, remote_dir: str,
           service: str, health_url: str, restart: bool) -> int:
    local_dir = Path(__file__).resolve().parent
    missing = [name for name in LOCAL_FILES if not (local_dir / name).is_file()]
    if missing:
        raise SystemExit("缺少文件：%s" % ", ".join(missing))

    client = _connect(host, port, user, password)
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        _run(client, "mkdir -p %s" % remote_dir)
        sftp = client.open_sftp()
        try:
            for name in LOCAL_FILES:
                remote = "%s/%s" % (remote_dir, name)
                _run(client, "cp -a %s %s.bak-%s 2>/dev/null || true" % (remote, remote, stamp))
                sftp.put(str(local_dir / name), remote)
                print("上传 %-22s %8d B" % (name, os.path.getsize(local_dir / name)))
        finally:
            sftp.close()

        if restart:
            print(_run(client, "systemctl restart %s && sleep 2 && systemctl is-active %s"
                       % (service, service)).strip())
        else:
            print("已跳过重启（--no-restart）")
    finally:
        client.close()

    if restart and health_url:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(health_url, timeout=8) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                print("健康检查 %s -> %s" % (health_url, payload))
                return 0
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(1)
        print("健康检查失败：%s" % last, file=sys.stderr)
        return 1
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="部署 GUI Agent 日志服务")
    parser.add_argument("--host", default="10.170.31.148")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--user", default="root")
    parser.add_argument("--password",
                        default=os.environ.get("GUI_AGENT_LOG_SSH_PASSWORD", ""))
    parser.add_argument("--remote-dir", default="/data/gui_agent_logs/server")
    parser.add_argument("--service", default="gui-agent-logs")
    parser.add_argument("--health-url", default="")
    parser.add_argument("--no-restart", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not args.password:
        raise SystemExit("缺少密码：--password 或 GUI_AGENT_LOG_SSH_PASSWORD")
    health = args.health_url or "http://%s:8003/api/v1/health" % args.host
    return deploy(args.host, args.port, args.user, args.password, args.remote_dir,
                  args.service, health, not args.no_restart)


if __name__ == "__main__":
    raise SystemExit(main())
