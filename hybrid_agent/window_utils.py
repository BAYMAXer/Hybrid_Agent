"""Windows 窗口工具：把指定 Chrome 进程的主窗口最大化（不抢前台）。"""
from __future__ import annotations

import ctypes
import sys


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint), ("flags", ctypes.c_uint),
                ("showCmd", ctypes.c_uint),
                ("ptMinPosition", ctypes.POINT), ("ptMaxPosition", ctypes.POINT),
                ("rcNormalPosition", ctypes.RECT)]


def maximize_process_windows(pid: int) -> int:
    """最大化指定进程的可见窗口；不改变前台窗口（不抢用户焦点）。

    旧实现用 SW_MAXIMIZE + SetForegroundWindow：会激活窗口并抢走用户
    正在用的焦点（外部用户实测投诉）。SetWindowPlacement 只设置窗口
    状态不激活；已最大化的窗口（IsZoomed）跳过，幂等。
    """
    if sys.platform != "win32" or not pid:
        return 0
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _lparam):
        proc_id = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if (proc_id.value == pid and user32.IsWindowVisible(hwnd)
                and not user32.IsZoomed(hwnd)):
            placement = _WINDOWPLACEMENT()
            placement.length = ctypes.sizeof(_WINDOWPLACEMENT)
            if user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
                placement.showCmd = 3  # SW_SHOWMAXIMIZED
                placement.flags = 0
                user32.SetWindowPlacement(hwnd, ctypes.byref(placement))
                found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return len(found)
