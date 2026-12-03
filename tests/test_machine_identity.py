"""machine_identity：并发隔离 home 必须共享物理机身份（看板不出现重复机器）。"""
import json
import threading

from hybrid_agent.remote_logs import machine_identity


def _write_machine(path, machine_id, name="PC"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "machine_id": machine_id, "name": name, "user": "alice",
        "os": "Windows 10", "version": "1.0.0",
    }, ensure_ascii=False), encoding="utf-8")


def test_identity_prefers_existing_home_file(tmp_path, monkeypatch):
    # 本 home 已有身份 → 沿用（默认安装 data_dir 即规范位置，行为不变）。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    home = tmp_path / "home"
    _write_machine(home / "machine.json", "home-id")
    _write_machine(tmp_path / "localappdata" / "GuiAgent" / "machine.json", "canon-id")
    assert machine_identity(home).machine_id == "home-id"


def test_identity_falls_back_to_canonical_home(tmp_path, monkeypatch):
    # worker/测试 home 未播种身份 → 回退规范位置，共享物理机身份；
    # 且不把身份写进隔离 home（永远跟随规范位置，不会再次漂移）。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    canonical = tmp_path / "localappdata" / "GuiAgent" / "machine.json"
    _write_machine(canonical, "canon-id")
    worker_home = tmp_path / "workers" / "w1"
    identity = machine_identity(worker_home)
    assert identity.machine_id == "canon-id"
    assert not (worker_home / "machine.json").exists()


def test_identity_created_at_canonical_when_missing(tmp_path, monkeypatch):
    # 全新机器：规范位置也没有 → 在规范位置新建；另一个隔离 home 来读时
    # 拿到同一个 ID，而不是各自生成。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    first = machine_identity(tmp_path / "workers" / "w1")
    canonical = tmp_path / "localappdata" / "GuiAgent" / "machine.json"
    assert canonical.is_file()
    second = machine_identity(tmp_path / "workers" / "w2")
    assert first.machine_id == second.machine_id
    assert first.machine_id == machine_identity(tmp_path / "workers" / "w3").machine_id


def test_identity_concurrent_creation_single_winner(tmp_path, monkeypatch):
    # 并发冷启动（worker 池/多 job 同时首跑）不能产生多个身份。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    results = []
    results_lock = threading.Lock()

    def worker(index):
        identity = machine_identity(tmp_path / "workers" / ("w%d" % index))
        with results_lock:
            results.append(identity.machine_id)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 8
    assert len(set(results)) == 1


def test_identity_selfheals_corrupt_canonical(tmp_path, monkeypatch):
    # 规范位置损坏 → 自愈重建，而不是退回各 home 各自为政。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    canonical = tmp_path / "localappdata" / "GuiAgent" / "machine.json"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text("{not json", encoding="utf-8")
    identity = machine_identity(tmp_path / "workers" / "w1")
    assert identity.machine_id
    reloaded = machine_identity(tmp_path / "workers" / "w2")
    assert reloaded.machine_id == identity.machine_id


def test_identity_without_localappdata_uses_data_dir(tmp_path, monkeypatch):
    # 极端环境（无 LOCALAPPDATA）：退回旧行为，身份落在 data_dir。
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    home = tmp_path / "home"
    identity = machine_identity(home)
    assert (home / "machine.json").is_file()
    assert machine_identity(home).machine_id == identity.machine_id
