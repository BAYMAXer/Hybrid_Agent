# -*- coding: utf-8 -*-
"""并发 worker 子进程入口：在隔离环境中执行单个任务。

由常驻服务的 WorkerPool 以子进程启动。隔离边界是环境变量：
  GUI_AGENT_HOME=<slot home>          独立 settings/runs/Chrome profile
  GUI_AGENT_BROWSER_PORT=<slot port>   独立浏览器调试端口
复用 GuiAgentRunner 的执行/文件验收/权威结果/日志上报逻辑。

协议（stdout，每行一个 JSON）：
  {"progress": {...}}   实时进度（父进程转发给 TaskManager）
  {"result":  {...}}    最终结果（最后一个 JSON 行）
退出码：0 成功，1 失败。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
from pathlib import Path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="gui-agent-worker")
    parser.add_argument("--spec", required=True, help="任务规格 JSON 文件路径")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    # 与主进程一致：注入企业 CA，否则 api.maas 等内网端点 SSL 验证失败。
    from ..exe_main import _inject_system_ca
    _inject_system_ca()
    from ..runtime_settings import load_runtime_settings
    from .runner import GuiAgentRunner
    from .tasks import TaskRecord

    settings = load_runtime_settings()
    runner = GuiAgentRunner(settings)
    record = TaskRecord(
        task_id=spec["task_id"],
        instruction=spec["instruction"],
        max_steps=int(spec.get("max_steps") or 0),
        expected_files=list(spec.get("expected_files") or []),
        output_dir=str(spec.get("output_dir") or ""),
        run_mode=str(spec.get("run_mode") or "production"),
    )
    cancel = threading.Event()

    def emit(payload):
        print(json.dumps({"progress": payload}, ensure_ascii=False), flush=True)

    try:
        result = runner.run(record, cancel, emit)
    except Exception as exc:  # noqa: BLE001
        result = {"success": False, "steps": 0, "answer": "",
                  "termination_reason": "task_error", "error": str(exc)[:500]}
    print(json.dumps({"result": result}, ensure_ascii=False), flush=True)
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    sys.exit(main())
