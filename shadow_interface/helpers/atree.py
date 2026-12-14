"""Windows UI Automation port of the Agent S4 seed's AT-SPI helpers."""

from collections import deque
import ctypes
from ctypes import wintypes
import json
import subprocess
import sys

from . import gui


_MAX_DEPTH = 6
_MAX_NODES = 100
_MAX_LABEL_LENGTH = 200
_QUERY_TIMEOUT = 12


def _describe(element):
    return {
        "name": (element.CurrentName or "")[:_MAX_LABEL_LENGTH],
        "role": element.CurrentLocalizedControlType or "",
        "control_type": element.CurrentControlType,
        "automation_id": (element.CurrentAutomationId or "")[:_MAX_LABEL_LENGTH],
        "enabled": bool(element.CurrentIsEnabled),
        "offscreen": bool(element.CurrentIsOffscreen),
        "focused": bool(element.CurrentHasKeyboardFocus),
    }


def _snapshot(automation, hwnd):
    root = automation.ElementFromHandle(hwnd)
    walker = automation.ControlViewWalker
    pending = deque([(root, None, 0)])
    nodes = []
    truncated = False

    while pending:
        element, parent, depth = pending.popleft()
        index = len(nodes)
        nodes.append({"parent": parent, **_describe(element)})
        if depth == _MAX_DEPTH:
            truncated |= bool(walker.GetFirstChildElement(element))
            continue

        child = walker.GetFirstChildElement(element)
        while child:
            if len(nodes) + len(pending) >= _MAX_NODES:
                truncated = True
                break
            pending.append((child, index, depth + 1))
            child = walker.GetNextSiblingElement(child)

    return {"window": hex(hwnd), "nodes": nodes, "truncated": truncated}


def _worker(query):
    from comtypes.client import CreateObject, GetModule

    uia = GetModule("UIAutomationCore.dll")
    automation = CreateObject(uia.CUIAutomation8, interface=uia.IUIAutomation2)
    automation.ConnectionTimeout = 2000
    automation.TransactionTimeout = 2500

    hwnd = gui._foreground()
    if query == "tree":
        data = _snapshot(automation, hwnd)
    elif query == "set_value":
        request = json.load(sys.stdin)
        element = automation.GetFocusedElement()
        if (not element or hwnd != request["hwnd"] or gui._window_title(hwnd) != request["title"]
                or element.CurrentAutomationId != request["control"] or element.CurrentIsPassword
                or element.CurrentControlType != uia.UIA_EditControlTypeId):
            raise RuntimeError("The expected foreground edit control is not focused.")
        value = element.GetCurrentPattern(uia.UIA_ValuePatternId).QueryInterface(uia.IUIAutomationValuePattern)
        if value.CurrentIsReadOnly or not element.CurrentHasKeyboardFocus or gui._foreground() != hwnd:
            raise RuntimeError("The edit control is read-only or lost focus.")
        value.SetValue(request["value"])
        if value.CurrentValue != request["value"]:
            raise RuntimeError("Value could not be verified. Inspect before retrying.")
        data = {"verified": True, "control": request["control"]}
    else:
        element = automation.GetFocusedElement()
        if not element:
            return
        data = _describe(element)
    if gui._foreground() != hwnd:
        raise RuntimeError("The foreground window changed during the UI Automation query.")
    print(json.dumps(data, ensure_ascii=False))


def _query(query, payload=None):
    # A UI Automation provider can block while answering. Use a short-lived
    # process so the task's Python kernel can always recover from a timeout.
    command = [sys.executable, "-X", "utf8", "-m", "shadow_interface.helpers.atree", query]
    try:
        result = subprocess.run(
            command, capture_output=True, encoding="utf-8", errors="replace", input=payload,
            timeout=_QUERY_TIMEOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"stdout": "", "stderr": f"UI Automation query failed: {exc}", "returncode": 2}
    return {"stdout": result.stdout, "stderr": result.stderr, "returncode": result.returncode}


def set_focused_value(hwnd, title, automation_id, value):
    """Set and verify an exact foreground UIA edit control. Inspect focus and handle before calling."""
    if not title or not automation_id or not isinstance(value, str):
        raise ValueError("Supply the window title, automation ID and a text value.")
    result = _query("set_value", json.dumps(dict(hwnd=hwnd, title=title, control=automation_id, value=value)))
    if result["returncode"]:
        raise RuntimeError(result["stderr"].strip())
    return json.loads(result["stdout"])


def get_accessibility_tree():
    """Return a bounded Windows accessibility tree for the foreground window.

    The result preserves the seed's stdout, stderr, and returncode fields.
    On success, stdout contains JSON with the window handle and a list of up to
    100 controls. Each control's parent is an earlier list index or null.
    """
    return _query("tree")


def get_window_list():
    """List visible titled windows, one line per window with handle, PID and title."""
    proc_id = gui._USER32.GetWindowThreadProcessId
    proc_id.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    proc_id.restype = wintypes.DWORD
    windows = []

    @gui._ENUM_WINDOWS_PROC
    def visit(hwnd, _):
        if not gui._USER32.IsWindowVisible(hwnd):
            return True
        title = " ".join(gui._window_title(hwnd).splitlines()).strip()
        if title:
            pid = wintypes.DWORD()
            proc_id(hwnd, ctypes.byref(pid))
            windows.append(f"{hex(hwnd)} {pid.value} {title}")
        return True

    gui._USER32.EnumWindows(visit, 0)
    return "\n".join(windows)


def get_focused_element():
    """Return the focused Windows control's role, name, and automation ID as JSON text."""
    result = _query("focused")
    if result["returncode"]:
        raise RuntimeError(result["stderr"].strip())
    return result["stdout"].strip()


if __name__ == "__main__":
    try:
        _worker(sys.argv[1])
    except Exception as exc:
        sys.exit(f"UI Automation query failed: {exc}")
