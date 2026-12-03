"""并发防护：队列上限、验收文件冲突、取消进程树、worker 线程存活。"""
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from hybrid_agent.mcp_service.pool import WorkerPool, _kill_process_tree
from hybrid_agent.mcp_service.tasks import TaskManager


def _blocked_run(block):
    def run(record, cancel, progress):
        block.wait(30)
        return {"success": True, "steps": 1, "answer": "ok",
                "termination_reason": "finished"}
    return run


def test_submit_rejects_queue_overflow():
    release = threading.Event()
    manager = TaskManager(_blocked_run(release), max_queue=2)
    try:
        manager.submit("占住 worker 的任务")  # running
        deadline = time.time() + 5
        while time.time() < deadline and not manager.status()["running_tasks"]:
            time.sleep(0.05)  # 等 worker 真正拿走第一个任务，避免竞态
        manager.submit("排队1")
        manager.submit("排队2")
        with pytest.raises(ValueError, match="队列已满"):
            manager.submit("排队3 被拒绝")
    finally:
        release.set()
        manager.shutdown()


def test_submit_rejects_overlapping_expected_files():
    release = threading.Event()
    manager = TaskManager(_blocked_run(release))
    try:
        first = manager.submit("下载报告", expected_files=[r"D:\out\报告.xlsx"])
        with pytest.raises(ValueError, match="重叠"):
            manager.submit("再下一次", expected_files=[r"D:\out\报告.xlsx"])
        # 大小写/分隔符归一后同样算重叠
        with pytest.raises(ValueError, match="重叠"):
            manager.submit("再下一次", expected_files=[r"d:\OUT\报告.XLSX"])
        # 不同文件不拦截
        second = manager.submit("下载另一份", expected_files=[r"D:\out\其他.xlsx"])
        assert second.task_id != first.task_id
    finally:
        release.set()
        manager.shutdown()


def test_submit_warns_on_same_output_dir():
    release = threading.Event()
    manager = TaskManager(_blocked_run(release))
    try:
        manager.submit("任务A", output_dir=r"D:\shared")
        second = manager.submit("任务B", output_dir=r"D:\shared")
        assert any("output_dir" in w for w in second.warnings)
        assert second.to_dict()["warnings"]  # MCP 结果里可见
    finally:
        release.set()
        manager.shutdown()


def test_worker_thread_survives_trim_of_own_record():
    """终态记录被 trim 后 done 事件仍要能 set（否则 worker 线程 KeyError 死亡）。"""
    release = threading.Event()

    def run(record, cancel, progress):
        if record.instruction == "blocker":
            release.wait(30)
        return {"success": True, "steps": 1, "answer": "ok",
                "termination_reason": "finished"}

    manager = TaskManager(run, max_queue=500)
    try:
        manager.submit("blocker")            # 占住唯一 worker
        for _ in range(100):                  # 100 个排队 → 共 101 条记录
            manager.submit("queued")
        release.set()
        # blocker 完成时 101 > max_records(100)，trim 会把刚终态的 blocker 删掉；
        # 旧实现随后 self._done[task_id].set() 直接 KeyError。
        deadline = time.time() + 30
        while time.time() < deadline:
            status = manager.status()
            if status["queue_depth"] == 0:
                break
            time.sleep(0.1)
        assert manager.status()["worker_alive"] is True
        assert manager.status()["queue_depth"] == 0
    finally:
        manager.shutdown()


def _alive(pid):
    call = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                          capture_output=True, text=True)
    return str(pid) in call.stdout


def test_kill_process_tree_kills_children():
    """杀 worker 必须连 Chrome 等子进程一起杀，否则留下孤儿浏览器。"""
    code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(60)'])\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", code],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True)
    try:
        child_pid = int(proc.stdout.readline().strip())
        assert _alive(child_pid)
        _kill_process_tree(proc)
        deadline = time.time() + 15
        while time.time() < deadline and (_alive(child_pid) or proc.poll() is None):
            time.sleep(0.2)
        assert proc.poll() is not None
        assert not _alive(child_pid)
    finally:
        _kill_process_tree(proc)


def test_pool_cancel_after_five_seconds_still_kills_worker(monkeypatch, tmp_path):
    """回归：旧 cancel_watcher 只等 5 秒，长任务取消不掉。"""
    real_popen = subprocess.Popen

    def fake_popen(command, **kwargs):
        return real_popen([sys.executable, "-c", "import time; time.sleep(120)"],
                          **kwargs)

    monkeypatch.setattr("hybrid_agent.mcp_service.pool.subprocess.Popen", fake_popen)
    settings = SimpleNamespace(workers=1, worker_base_port=9600, data_dir=tmp_path)
    pool = WorkerPool(settings)
    record = SimpleNamespace(task_id="t-cancel", instruction="长任务", max_steps=5,
                             expected_files=[], output_dir="", run_mode="local")
    cancel = threading.Event()
    started = time.time()

    def delayed_cancel():
        time.sleep(6)  # 超过旧实现的 5 秒窗口
        cancel.set()

    threading.Thread(target=delayed_cancel, daemon=True).start()
    result = pool._run_in_slot(pool._slots.get(), record, cancel, None)
    elapsed = time.time() - started
    assert result["termination_reason"] == "cancelled"
    assert elapsed < 60  # 120s 的假 worker 被及时杀掉
    pool.shutdown()
