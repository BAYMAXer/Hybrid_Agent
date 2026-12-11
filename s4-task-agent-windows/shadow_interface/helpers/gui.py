"""Windows desktop primitives for the S4 Shadow Interface."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path

import pyautogui

from ._grounding import locate


_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_ENUM_WINDOWS_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_KEY_NAMES = {
    "control": "ctrl", "escape": "esc", "return": "enter", "page_up": "pageup",
    "page_down": "pagedown", "super": "win",
}


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("virtual_key", wintypes.WORD),
        ("scan", wintypes.WORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra_info", wintypes.WPARAM),
    ]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("data", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra_info", wintypes.WPARAM),
    ]


class _InputData(ctypes.Union):
    _fields_ = [("keyboard", _KeyboardInput), ("mouse", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("data", _InputData)]


_USER32.GetForegroundWindow.argtypes = ()
_USER32.GetForegroundWindow.restype = wintypes.HWND
_USER32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_USER32.GetWindowTextW.restype = ctypes.c_int
_USER32.EnumWindows.argtypes = (_ENUM_WINDOWS_PROC, wintypes.LPARAM)
_USER32.EnumWindows.restype = wintypes.BOOL
_USER32.IsWindowVisible.argtypes = (wintypes.HWND,)
_USER32.IsWindowVisible.restype = wintypes.BOOL
_USER32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)
_USER32.SendInput.restype = wintypes.UINT


def _window_title(hwnd):
    title = ctypes.create_unicode_buffer(512)
    _USER32.GetWindowTextW(hwnd, title, len(title))
    return title.value


def _foreground():
    hwnd = _USER32.GetForegroundWindow()
    if not hwnd:
        raise RuntimeError("Windows has no foreground window. Check the interactive desktop.")
    return hwnd


def get_active_window() -> str:
    """Return the title of the foreground window."""
    return _window_title(_foreground())


def open_file(path: str) -> None:
    """Open an existing file in Windows."""
    run_dir = Path(os.environ.get("AGENT_S4_RUN_DIR") or Path.cwd())
    target = (run_dir / path).resolve(strict=True)
    if not target.is_file():
        raise ValueError("Choose an existing file.")
    os.startfile(target)


def take_screenshot(path: str = "screenshot.png") -> str:
    """Save a PNG inside the run directory and return its absolute path.

    Captures the primary display. Use a fresh filename for each screenshot
    you want to keep.
    """
    run_dir = Path(os.environ.get("AGENT_S4_RUN_DIR") or Path.cwd()).resolve()
    output = (run_dir / path).resolve()
    if output.suffix.lower() != ".png" or not output.is_relative_to(run_dir):
        raise ValueError("Choose a .png path inside the run directory.")

    _foreground()
    width, height = pyautogui.size()
    image = pyautogui.screenshot(region=(0, 0, width, height))
    image.save(output)
    return str(output)


def call_grounding_model(screenshot_path, target_description, max_retries=3):
    """Locate a described UI element in a PNG and return {"text": "(x,y)"}.

    Sends the screenshot to the configured vision model. The result is in pixels
    relative to the screenshot.
    """
    return locate(screenshot_path, target_description, max_retries)


def click_at(x: int, y: int, button: str = "left", clicks: int = 1) -> None:
    """Click once or twice at screenshot pixel coordinates with the chosen button."""
    x, y, clicks = int(x), int(y), int(clicks)
    if button not in {"left", "right", "middle"} or clicks not in {1, 2}:
        raise ValueError("Use left, right, or middle and one or two clicks.")
    _foreground()
    width, height = pyautogui.size()
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("The click must be inside the screenshot area.")
    pyautogui.click(x, y, clicks=clicks, interval=0.1, button=button)


def key_press(keys: str) -> None:
    """Press a key or shortcut such as Enter, Ctrl+A, or Ctrl+S."""
    parts = [part.strip().lower() for part in keys.split("+")]
    normalized = [_KEY_NAMES.get(part, part) for part in parts]
    if not all(pyautogui.isValidKey(key) for key in normalized):
        raise ValueError(f"Unsupported key or shortcut: {keys!r}.")
    _foreground()
    pyautogui.hotkey(*normalized)


def type_text(text: str) -> None:
    """Type Unicode text and newlines into the foreground app."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text:
        return
    if any(ord(char) < 32 and char != "\n" for char in text):
        raise ValueError("Use key_press for control characters other than line breaks.")

    inputs = []
    data = text.encode("utf-16-le")
    for offset in range(0, len(data), 2):
        scan = int.from_bytes(data[offset:offset + 2], "little")
        # KEYEVENTF_UNICODE bypasses the active keyboard layout and IME.
        virtual_key, flags = 0, 0x0004
        if scan == 0x000A:
            virtual_key, scan, flags = 0x0D, 0, 0  # VK_RETURN
        for event_flags in (flags, flags | 0x0002):  # KEYEVENTF_KEYUP
            keyboard = _KeyboardInput(virtual_key, scan, event_flags, 0, 0)
            inputs.append(_Input(1, _InputData(keyboard=keyboard)))  # INPUT_KEYBOARD

    _foreground()
    events = (_Input * len(inputs))(*inputs)
    sent = _USER32.SendInput(len(events), events, ctypes.sizeof(_Input))
    if sent != len(events):
        raise RuntimeError(f"Windows accepted only {sent} of {len(events)} keyboard events.")
