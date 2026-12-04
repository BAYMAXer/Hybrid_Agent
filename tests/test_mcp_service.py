import asyncio
import threading
import time

import pytest
from mcp import Client

from hybrid_agent.runtime_settings import load_runtime_settings
from hybrid_agent.mcp_service.server import build_service, _contract
from hybrid_agent.mcp_service.tasks import TaskCancelled, TaskManager
from tests.support import cloud_env


def _success(record, cancel, progress):
    progress({"step": 1, "action": {"action": "click", "args": {}}})
    return {"success": True, "steps": 1, "answer": "完成", "termination_reason": "finished",
            "score": 1.0, "duration_s": 0.01}


def test_contract_accepts_manager_wait_dict():
    result = _contract({"task_id": "t1", "status": "succeeded", "error": "",
                        "progress": {}, "result": {"answer": "ok", "steps": 2}})
    assert result["kind"] == "complete_text"
    assert result["success"] is True
    assert result["answer"] == "ok"


def test_task_manager_success():
    manager = TaskManager(_success)
    try:
        record = manager.submit("打开百度")
        result = manager.wait(record.task_id, timeout_seconds=5)
        assert result["status"] == "succeeded"
        assert result["result"]["answer"] == "完成"
        assert result["progress"]["step"] == 1
        assert manager.list()[0]["task_id"] == record.task_id
    finally:
        manager.shutdown()


def test_task_manager_rejects_bad_input():
    manager = TaskManager(_success)
    try:
        with pytest.raises(ValueError):
            manager.submit("   ")
        with pytest.raises(ValueError):
            manager.submit("x" * 9000)
        with pytest.raises(ValueError):
            manager.submit("x", max_steps=-1)
    finally:
        manager.shutdown()


def test_task_manager_cancel_running():
    started = threading.Event()

    def slow(record, cancel, progress):
        started.set()
        for _ in range(200):
            if cancel.is_set():
                raise TaskCancelled()
            time.sleep(0.01)
        return {"success": True}

    manager = TaskManager(slow)
    try:
        record = manager.submit("慢任务")
        assert started.wait(3)
        outcome = manager.cancel(record.task_id)
        assert outcome["cancel_requested"] is True
        result = manager.wait(record.task_id, timeout_seconds=5)
        assert result["status"] == "cancelled"
        assert result["error"] == "cancelled"
    finally:
        manager.shutdown()


def test_queue_is_serial():
    order = []
    lock = threading.Lock()

    def run(record, cancel, progress):
        with lock:
            order.append(record.instruction)
        time.sleep(0.05)
        return {"success": True, "steps": 1, "answer": record.instruction}

    manager = TaskManager(run)
    try:
        first = manager.submit("a")
        second = manager.submit("b")
        manager.wait(first.task_id, 5)
        manager.wait(second.task_id, 5)
        assert order == ["a", "b"]
    finally:
        manager.shutdown()


class _FakeRunner:
    def __init__(self):
        self.calls = []

    def run(self, record, cancel, progress):
        self.calls.append(record.instruction)
        progress({"step": 2})
        return {"success": True, "steps": 2, "answer": "ok", "termination_reason": "finished",
                "score": 1.0, "duration_s": 0.2}

    def shutdown(self):
        pass

    def browser_state(self):
        return {"port": 9333, "mode": "persistent"}


def test_mcp_tools_in_memory():
    settings = load_runtime_settings(cloud_env())
    assert settings.ready
    runner = _FakeRunner()
    service = build_service(settings, runner=runner)
    try:
        async def scenario():
            async with Client(service.server) as client:
                tools = await client.list_tools()
                started = await client.call_tool(
                    "run_task", {"instruction": "打开浏览器", "wait_seconds": 5})
                status = await client.call_tool("agent_status", {})
                return tools, started, status

        tools, started, status = asyncio.run(scenario())
        names = {tool.name for tool in tools.tools}
        assert {"run_task", "wait_task", "get_task", "list_tasks", "cancel_task",
                "agent_status"} <= names
        text = "".join(getattr(item, "text", "") for item in started.content)
        assert "succeeded" in text
        status_text = "".join(getattr(item, "text", "") for item in status.content)
        assert '"ok": true' in status_text
    finally:
        service.shutdown()


CORE_TOOLS = {"run_task", "wait_task", "get_task", "list_tasks", "cancel_task",
              "agent_status"}
LEGACY_TOOLS = {"start_browser_flow", "wait_browser_flow", "continue_browser_flow",
                "browser_status", "browser_cancel", "browser_bridge_status"}


def test_legacy_tools_hidden_by_default():
    """对外只暴露 6 个核心工具：browser-agent/v1 别名默认关闭。"""
    settings = load_runtime_settings(cloud_env())
    service = build_service(settings, runner=_FakeRunner())
    try:
        async def scenario():
            async with Client(service.server) as client:
                return await client.list_tools()

        names = {tool.name for tool in asyncio.run(scenario()).tools}
        assert names == CORE_TOOLS
    finally:
        service.shutdown()


def test_legacy_tools_enabled_by_env(monkeypatch):
    monkeypatch.setenv("GUI_AGENT_LEGACY_TOOLS", "1")
    settings = load_runtime_settings(cloud_env())
    service = build_service(settings, runner=_FakeRunner())
    try:
        async def scenario():
            async with Client(service.server) as client:
                return await client.list_tools()

        names = {tool.name for tool in asyncio.run(scenario()).tools}
        assert LEGACY_TOOLS <= names
    finally:
        service.shutdown()
