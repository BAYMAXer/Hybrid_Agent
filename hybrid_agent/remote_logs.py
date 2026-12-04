"""把本机任务事件增量上传到中央日志服务（默认走公司网关 apigw-dgg-b0.huawei.com/api/GUIAgent）。

只上传两类数据，接口很少：
- ``POST /api/v1/ingest``：机器/任务元数据 + 事件批量；
- ``POST /api/v1/images/...``：截图原始字节。

上传在后台线程完成，不阻塞智能体；服务不可达时保留本地 ``events.jsonl`` 并重试，
不会因为日志失败影响任务本身。
"""
from __future__ import annotations

import json
import logging
import os
import platform
import socket
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from .config import CONFIG_DIR

LOG = logging.getLogger("gui_agent.remote_logs")
DEFAULT_LOG_URL = "https://apigw-dgg-b0.huawei.com/api/GUIAgent"
DEFAULT_LOG_TOKEN = "bb04152fb8a42e9aec97a5d099740b986384425f4599379e"
DEFAULT_LOG_HW_APPKEY = "QgPFBtBtU88m2dzBSfZglg=="
DEFAULT_LOG_HW_ID = "S00000000000000000000000000002638"
ASSET_PREFIX = "assets/"


def log_endpoints(url: str) -> tuple[str, str]:
    """兼容本地 /api/v1 与网关 /api/GUIAgent 两种日志服务路径。"""
    base = str(url or "").rstrip("/")
    if base.endswith("/api/GUIAgent"):
        return base + "/ingest", base + "/images"
    return base + "/api/v1/ingest", base + "/api/v1/images"


@dataclass
class MachineIdentity:
    machine_id: str
    name: str
    user: str
    os: str
    version: str


def _version() -> str:
    try:
        return (CONFIG_DIR.parent / "VERSION").read_text(encoding="utf-8").strip() or "0.2.0"
    except OSError:
        return "0.2.0"


def _canonical_machine_path() -> Optional[Path]:
    """同一物理机的规范身份位置：``%LOCALAPPDATA%\\GuiAgent\\machine.json``。

    ``GUI_AGENT_HOME`` 会被并发 worker / 测试隔离到任意目录；机器身份必须跟随
    物理机而不是数据目录，否则看板会出现同一台机器的多个分身。
    """
    base = os.environ.get("LOCALAPPDATA") or ""
    if not base:
        return None
    return Path(base) / "GuiAgent" / "machine.json"


def _load_identity(path: Path) -> Optional[MachineIdentity]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(data, dict) and data.get("machine_id")):
        return None
    return MachineIdentity(**{key: str(data.get(key, ""))
                              for key in ("machine_id", "name", "user", "os", "version")})


def _save_identity(path: Path, identity: MachineIdentity) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(asdict(identity), ensure_ascii=False, indent=2),
                         encoding="utf-8")
    os.replace(temporary, path)


def _create_identity_first_win(path: Path,
                               identity: MachineIdentity) -> Optional[MachineIdentity]:
    """并发安全地创建身份文件：先到先得，后到者读先到者的内容。

    用硬链接做原子“已存在即失败”，避免两个并发 worker 同时冷启动时
    各自生成不同 machine_id（这正是看板出现重复机器的根因）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("%s.new-%s" % (path.name, uuid.uuid4().hex))
    temporary.write_text(json.dumps(asdict(identity), ensure_ascii=False, indent=2),
                         encoding="utf-8")
    try:
        try:
            os.link(temporary, path)  # path 已存在 → FileExistsError → 用先到者的
        except FileExistsError:
            pass
        except OSError:
            # 文件系统不支持硬链接时尽力覆盖（Windows NTFS 正常不会走到这里）
            os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass
    return _load_identity(path)


def machine_identity(data_dir: Path) -> MachineIdentity:
    """返回本物理机的稳定身份；重启/升级/并发隔离 home 后都不变。

    查找顺序：

    1. ``<data_dir>/machine.json``：本 home 已有身份（默认安装即规范位置）；
    2. 规范位置 ``%LOCALAPPDATA%\\GuiAgent\\machine.json``：worker/测试 home
       未播种身份时回退，与物理机共享同一身份；
    3. 都没有 → 在规范位置新建（并发时先到先得）；规范位置不可用
       （无 LOCALAPPDATA）才落到 ``<data_dir>``。
    """
    path = Path(data_dir) / "machine.json"
    identity = _load_identity(path)
    if identity is not None:
        # 升级 exe 后版本号跟着更新，machine_id 保持不变。
        identity.version = _version()
        _save_identity(path, identity)
        return identity
    canonical = _canonical_machine_path()
    if canonical is not None and canonical != path:
        identity = _load_identity(canonical)
        if identity is not None:
            identity.version = _version()
            _save_identity(canonical, identity)
            return identity
    fresh = MachineIdentity(
        machine_id=uuid.uuid4().hex,
        name=socket.gethostname() or "unknown",
        user=os.environ.get("USERNAME") or os.environ.get("USER") or "",
        os="%s %s" % (platform.system(), platform.release()),
        version=_version(),
    )
    if canonical is not None:
        winner = _create_identity_first_win(canonical, fresh)
        if winner is None:
            # 规范位置存在但内容损坏：自愈覆盖，避免各 home 各自为政。
            _save_identity(canonical, fresh)
            winner = fresh
        return winner
    _save_identity(path, fresh)
    return fresh


class RemoteLogUploader:
    def __init__(self, *, url: str, token: str, machine: MachineIdentity,
                 task: Dict[str, Any], event_path: Path,
                 hw_appkey: str = "", hw_id: str = "", requester: str = "",
                 interval: float = 2.0, batch_size: int = 30):
        self.url = url.rstrip("/")
        self.token = token
        self.hw_appkey = hw_appkey
        self.hw_id = hw_id
        self.requester = requester
        self.ingest_url, self.images_url = log_endpoints(self.url)
        self.machine = machine
        self.task = dict(task)
        self.event_path = Path(event_path)
        self.assets_dir = self.event_path.parent / "assets"
        self.interval = interval
        self.batch_size = batch_size
        self._offset = 0
        self._seq = 0
        self._batch: List[Dict[str, Any]] = []
        self._images: List[str] = []
        self._sent_images = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="gui-agent-logs", daemon=True)
        self._client = httpx.Client(trust_env=False, timeout=15)
        self._warned = False
        self._meta_sent = False
        self._meta_next = 0.0
        self._finalized = False

    # ---- 生命周期 -------------------------------------------------------
    def start(self) -> None:
        self._thread.start()

    def finalize(self, *, status: str, success: bool, answer: str = "", steps: int = 0) -> None:
        with self._lock:
            self._finalized = True
            self.task.update(status=status, success=bool(success),
                             answer=answer or "", steps=int(steps or 0),
                             updated_at=time.time())

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._thread.join(timeout=timeout)
        with self._lock:
            remaining = list(self._batch)
            self._batch.clear()
        self._post(remaining, final=True)
        self._client.close()

    # ---- 后台循环 -------------------------------------------------------
    def _loop(self) -> None:
        next_flush = time.time() + self.interval
        while not self._stop.is_set():
            try:
                if not self._meta_sent and time.time() >= self._meta_next:
                    self._meta_sent = self._post([], final=False)
                    if not self._meta_sent:
                        self._meta_next = time.time() + 5.0
                self._read_new()
                with self._lock:
                    ready = len(self._batch) >= self.batch_size or time.time() >= next_flush
                if ready:
                    self._flush()
                    next_flush = time.time() + self.interval
            except Exception as exc:  # noqa: BLE001  日志绝不能拖垮任务
                if not self._warned:
                    LOG.warning("日志上传循环异常：%s", exc)
                    self._warned = True
            time.sleep(0.4)
        try:
            self._read_new()
            self._flush(final=True)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("日志最终上传失败：%s", exc)

    def _read_new(self) -> None:
        if not self.event_path.is_file():
            return
        with self.event_path.open("rb") as handle:
            handle.seek(self._offset)
            data = handle.read()
        end = data.rfind(b"\n")
        if end < 0:
            return
        chunk = data[:end + 1]
        self._offset += len(chunk)
        for raw in chunk.splitlines():
            if not raw.strip():
                continue
            try:
                event = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            with self._lock:
                self._seq += 1
                event["seq"] = self._seq
                self._batch.append(event)
                if event.get("event_type") == "episode_end" and not self._finalized:
                    outcome = event.get("outcome") or {}
                    self.task.update(
                        status="succeeded" if outcome.get("success") else "failed",
                        success=outcome.get("success"), answer=outcome.get("final_answer") or "",
                        steps=outcome.get("steps") or self.task.get("steps") or 0)
            for name in _asset_refs(event):
                if name not in self._sent_images and name not in self._images:
                    self._images.append(name)

    def _flush(self, final: bool = False) -> None:
        with self._lock:
            batch = list(self._batch)
            self._batch.clear()
            images = list(self._images)
            self._images.clear()
        if not batch and not images:
            return
        failed_images = self._upload_images(images, final=final)
        if failed_images:
            with self._lock:
                self._images.extend(failed_images)
        if batch:
            if not self._post(batch, final=final):
                with self._lock:
                    # 保留最近 2000 条，避免服务长期不可达时无限占用内存。
                    self._batch = (batch + self._batch)[-2000:]

    # ---- 网络 -----------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-Log-Token"] = self.token
        if self.hw_appkey:
            headers["X-HW-APPKEY"] = self.hw_appkey
        if self.hw_id:
            headers["X-HW-ID"] = self.hw_id
        return headers

    def _post(self, events: List[Dict[str, Any]], final: bool = False) -> bool:
        payload = {"machine": asdict(self.machine), "task": self.task, "events": events}
        for attempt in range(2 if final else 1):
            try:
                response = self._client.post(self.ingest_url, json=payload,
                                             headers=self._headers())
                if response.status_code < 300:
                    self._warned = False
                    return True
                if not self._warned:
                    LOG.warning("日志服务返回 %s：%s", response.status_code, response.text[:200])
                    self._warned = True
            except Exception as exc:  # noqa: BLE001
                if not self._warned:
                    LOG.warning("日志服务不可达（%s）：%s", self.url, type(exc).__name__)
                    self._warned = True
            if attempt == 0 and final:
                time.sleep(0.5)
        return False

    def _upload_images(self, names: List[str], final: bool = False) -> List[str]:
        failed: List[str] = []
        for name in names:
            if name in self._sent_images:
                continue
            path = self.assets_dir / name
            if not path.is_file():
                failed.append(name)
                continue
            endpoint = self.images_url
            try:
                data = path.read_bytes()
                headers = dict(self._headers())
                headers.update({"Content-Type": "application/octet-stream",
                                "X-Machine-Id": self.machine.machine_id,
                                "X-Task-Id": self.task["task_id"],
                                "X-Image-Id": name})
                response = self._client.post(endpoint, content=data, headers=headers)
                if response.status_code < 300:
                    self._sent_images.add(name)
                else:
                    failed.append(name)
            except Exception as exc:  # noqa: BLE001
                failed.append(name)
                if not self._warned:
                    LOG.warning("截图上传失败 %s：%s", name, type(exc).__name__)
                    self._warned = True
        return failed


def _asset_refs(value: Any) -> List[str]:
    """递归找出事件里引用的 assets/<sha>.png。"""
    found: List[str] = []
    if isinstance(value, str):
        if value.startswith(ASSET_PREFIX) and len(value) > len(ASSET_PREFIX):
            found.append(value[len(ASSET_PREFIX):])
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_asset_refs(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(_asset_refs(item))
    return found
