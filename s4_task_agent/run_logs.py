"""Discover and read Task Agent run artifacts within a configured log root."""

import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import os
import re
import time
from urllib.parse import urlencode


_RUN_NAME = re.compile(r"(?:api|s4)-[A-Za-z0-9_-]+\Z")
_DIAGNOSTIC_BYTES = 64 * 1024
_METADATA_BYTES = 2 * 1024 * 1024
_PNG_HEADER = b"\x89PNG\r\n\x1a\n"
_STAGED_DIRECTORIES = {"kernel", "config", "sessions", "shadow_interface", "__pycache__"}
_NATIVE_ARTIFACTS = ("run_state.json", "result.json", "trajectory.jsonl", "input.json",
                     "prime-stderr.log", "local-model.log")
_REQUEST_ARTIFACTS = ("task.txt", "runner.log", "api_status.json")


def _iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="milliseconds")


def _safe_path(root, path):
    """Only allow paths that resolve to the same location inside the root."""
    try:
        resolved = path.resolve(strict=True)
        if resolved.is_relative_to(root) and resolved == path:
            return resolved
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _relative_parts(value):
    parts = value.split("/")
    if (len(value) > 1024 or any(part in {"", ".", ".."} or "\\" in part or ":" in part
                                 for part in parts)):
        return None
    return parts


def _has_artifacts(folder, names):
    return any((path := folder / name).is_file() and _safe_path(folder, path) for name in names)


def _read_json(folder, name):
    path = _safe_path(folder, folder / name)
    try:
        if path is not None and path.is_file():
            with path.open("rb") as file:
                raw = file.read(_METADATA_BYTES + 1)
            if len(raw) <= _METADATA_BYTES:
                value = json.loads(raw.decode("utf-8-sig"))
                if isinstance(value, dict):
                    return value
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _read_text(folder, name, *, tail=False):
    path = _safe_path(folder, folder / name)
    if path is None or not path.is_file():
        return None
    limit = _DIAGNOSTIC_BYTES if tail else _METADATA_BYTES
    try:
        with path.open("rb") as file:
            length = file.seek(0, os.SEEK_END)
            file.seek(max(0, length - limit) if tail else 0)
            raw = file.read(limit)
    except OSError:
        return None
    return {"name": name, "text": raw.decode("utf-8-sig", errors="replace"), "truncated": length > limit}


def _is_running(state):
    """Check liveness and reject a Windows PID reused since the run started."""
    pid, started = state.get("pid"), state.get("started_at")
    if os.name != "nt" or not isinstance(pid, int) or not 0 < pid <= 0xFFFFFFFF or not started:
        return False
    try:
        started = datetime.fromisoformat(started).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    times_ptr = ctypes.POINTER(wintypes.FILETIME)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, times_ptr, times_ptr, times_ptr, times_ptr)
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        times = [wintypes.FILETIME() for _ in range(4)]
        if (not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value != 259
                or not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times))):
            return False
        created = (((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime) / 10_000_000
                   - 11_644_473_600)
        # The ISO timestamp is rounded to milliseconds and the process starts first.
        return created <= started + 0.01
    finally:
        kernel.CloseHandle(handle)


def _birth_time(path):
    info = path.stat()
    return getattr(info, "st_birthtime", info.st_ctime)


def _updated_time(*paths):
    times = []
    for path in paths:
        try:
            if _safe_path(path.parent, path):
                times.append(path.stat().st_mtime)
        except OSError:
            pass
    return max(times, default=time.time())


def _legacy_task(run_dir):
    path = _safe_path(run_dir, run_dir / "trajectory.jsonl")
    if path is None:
        return ""
    try:
        with path.open("rb") as file:
            remaining = _DIAGNOSTIC_BYTES
            while remaining > 0:
                line = file.readline(remaining + 1)
                if not line or len(line) > remaining:
                    break
                remaining -= len(line)
                try:
                    event = json.loads(line.decode("utf-8-sig"))
                except (ValueError, RecursionError):
                    continue
                message = event.get("message") if isinstance(event, dict) else None
                if not isinstance(message, dict) or message.get("role") != "user":
                    continue
                content = message.get("content", [])
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    return "\n".join(block["text"] for block in content if isinstance(block, dict)
                                     and isinstance(block.get("text"), str))
    except OSError:
        pass
    return ""


class RunLogs:
    def __init__(self, root, active_request):
        self.root = root.resolve()
        self._active_request = active_request

    def resolve(self, run_id):
        parts = _relative_parts(run_id)
        if not parts or not _RUN_NAME.fullmatch(parts[-1]):
            return None
        run = _safe_path(self.root, self.root.joinpath(*parts))
        return run if run is not None and run.is_dir() and self._is_run(run) else None

    def _is_run(self, folder):
        if folder.name.startswith("s4-"):
            return _has_artifacts(folder, _NATIVE_ARTIFACTS)
        return (folder == self._active_request() or _has_artifacts(folder, _REQUEST_ARTIFACTS)
                or self._run_dir(folder) != folder)

    def _run_dir(self, request_dir):
        if not request_dir.name.startswith("api-"):
            return request_dir
        for candidate in sorted(request_dir.glob("s4-*")):
            path = _safe_path(request_dir, candidate)
            if path is not None and path.is_dir() and _has_artifacts(path, _NATIVE_ARTIFACTS):
                return path
        return request_dir

    def trajectory(self, request_dir):
        folder = self._run_dir(request_dir)
        return _safe_path(folder, folder / "trajectory.jsonl")

    def _screenshots(self, run_dir, run_id):
        images = []
        for folder, directories, files in run_dir.walk(follow_symlinks=False):
            directories[:] = [name for name in directories if name not in _STAGED_DIRECTORIES
                              and not name.startswith(".") and _safe_path(run_dir, folder / name)]
            for name in files:
                path = folder / name
                if (not name.startswith(".") and path.suffix.lower() == ".png"
                        and _safe_path(run_dir, path) and path.is_file()):
                    images.append(path.relative_to(run_dir).as_posix())
        return [{"name": name, "url": "/api/screenshot?" + urlencode({"id": run_id, "name": name})}
                for name in sorted(images)]

    def _snapshot(self, request_dir, *, detail=False):
        run_id = request_dir.relative_to(self.root).as_posix()
        run_dir = self._run_dir(request_dir)
        is_api = request_dir.name.startswith("api-")
        state = _read_json(run_dir, "run_state.json")
        result = _read_json(run_dir, "result.json")
        context = _read_json(run_dir, "input.json") if detail else {}
        api_result = _read_json(request_dir, "api_status.json") if is_api else {}
        active = not result and not api_result and (
            self._active_request() == request_dir or state.get("status") == "running" and _is_running(state)
        )
        status = (result.get("status") or api_result.get("status") or ("running" if active else None)
                  or (state.get("status") if state.get("status") != "running" else "interrupted") or "incomplete")
        phase = state.get("phase") or ("setup" if active else None)
        if active and (_read_json(request_dir, "browser-state.json") or {}).get("waiting_since"):
            phase = "waiting_login"
        input_task = state.get("task") or context.get("task")
        if not input_task and is_api:
            task_file = _read_text(request_dir, "task.txt")
            input_task = task_file["text"] if task_file else None
        task = input_task or _legacy_task(run_dir)
        started = _birth_time(request_dir)
        entry = {
            "id": run_id, "task": task if detail else task[:300], "status": status, "phase": phase,
            "model": result.get("model") or state.get("model") or context.get("model"),
            "interface_version": result.get("interface_version") or state.get("interface_version"),
            "interface_commit": result.get("interface_commit") or state.get("interface_commit"),
            "started_at": state.get("started_at") or _iso(started),
            "updated_at": _iso(_updated_time(request_dir, run_dir / "trajectory.jsonl",
                                             run_dir / "result.json", run_dir / "run_state.json",
                                             request_dir / "runner.log", request_dir / "api_status.json")),
            "elapsed_seconds": result.get("elapsed_seconds", state.get("elapsed_seconds")),
            "source": "api" if is_api else "cli", "active": bool(active),
        }
        if active and entry["elapsed_seconds"] is None:
            entry["elapsed_seconds"] = round(max(0, time.time() - started), 1)
        if detail:
            entry["summary"] = result or api_result or ({"error": state["error"]} if state.get("error") else {})
            entry["context"] = {"task": task, **context}
            entry["screenshots"] = self._screenshots(run_dir, run_id)
            logs = [(run_dir, "prime-stderr.log"), (run_dir, "local-model.log")]
            if is_api:
                logs.insert(0, (request_dir, "runner.log"))
            entry["diagnostics"] = [log for folder, name in logs if (log := _read_text(folder, name, tail=True))]
        return entry

    def list_runs(self):
        entries = []
        for folder, directories, _files in self.root.walk(follow_symlinks=False):
            for name in directories[:]:
                path = _safe_path(self.root, folder / name)
                if path is None or name.startswith("."):
                    directories.remove(name)
                elif _RUN_NAME.fullmatch(name) and self._is_run(path):
                    directories.remove(name)
                    try:
                        entries.append(self._snapshot(path))
                    except OSError:
                        continue  # The run can be deleted while enumerating it.
        return sorted(entries, key=lambda run: (run["active"], run["updated_at"]), reverse=True)

    def detail(self, request_dir):
        return self._snapshot(request_dir, detail=True)

    def screenshot(self, request_dir, name):
        parts = _relative_parts(name)
        if (not parts or not parts[-1].lower().endswith(".png")
                or any(part.startswith(".") for part in parts)
                or any(part in _STAGED_DIRECTORIES for part in parts[:-1])):
            return None
        run_dir = self._run_dir(request_dir)
        path = _safe_path(run_dir, run_dir.joinpath(*parts))
        try:
            if path is not None and path.is_file():
                with path.open("rb") as file:
                    data = file.read(32 * 1024 * 1024 + 1)
                if len(data) <= 32 * 1024 * 1024 and data.startswith(_PNG_HEADER):
                    return data
        except OSError:
            pass
        return None
