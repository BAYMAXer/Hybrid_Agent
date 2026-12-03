"""Windows 窗口工具：把指定 Chrome 进程的主窗口最大化。"""
from __future__ import annotations

import ctypes
import sys


def maximize_process_windows(pid: int) -> int:
    if sys.platform != "win32" or not pid:
        return 0
    user32 = ctypes.windll.user32
    SW_MAXIMIZE = 3
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _lparam):
        proc_id = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value == pid and user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, SW_MAXIMIZE)
            user32.SetForegroundWindow(hwnd)
            found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return len(found)
