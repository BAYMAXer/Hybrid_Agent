"""Windows desktop primitives for the S4 Shadow Interface."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import time

import pyautogui

from ._grounding import locate


_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_ENUM_WINDOWS_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_EDITOR_CLASSES = {"edit", "richedit50w", "richeditd2dpt"}
_NOTEPAD_KEYS = {
    "backspace", "delete", "down", "end", "enter", "esc", "home", "left",
    "pagedown", "pageup", "right", "space", "tab", "up", "ctrl+a", "ctrl+s",
    "ctrl+y", "ctrl+z", "shift+end", "shift+home", "shift+left", "shift+right",
}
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
_USER32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_USER32.GetClassNameW.restype = ctypes.c_int
_USER32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_USER32.GetWindowTextW.restype = ctypes.c_int
_USER32.SetForegroundWindow.argtypes = (wintypes.HWND,)
_USER32.SetForegroundWindow.restype = wintypes.BOOL
_USER32.EnumWindows.argtypes = (_ENUM_WINDOWS_PROC, wintypes.LPARAM)
_USER32.EnumWindows.restype = wintypes.BOOL
_USER32.EnumChildWindows.argtypes = (wintypes.HWND, _ENUM_WINDOWS_PROC, wintypes.LPARAM)
_USER32.EnumChildWindows.restype = wintypes.BOOL
_USER32.IsWindowVisible.argtypes = (wintypes.HWND,)
_USER32.IsWindowVisible.restype = wintypes.BOOL
_USER32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_USER32.GetClientRect.restype = wintypes.BOOL
_USER32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
_USER32.ClientToScreen.restype = wintypes.BOOL
_USER32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)
_USER32.SendInput.restype = wintypes.UINT


def _window_title(hwnd):
    title = ctypes.create_unicode_buffer(512)
    _USER32.GetWindowTextW(hwnd, title, len(title))
    return title.value


def _window_class(hwnd):
    class_name = ctypes.create_unicode_buffer(256)
    _USER32.GetClassNameW(hwnd, class_name, len(class_name))
    return class_name.value.casefold()


def _is_notepad(hwnd, path):
    return bool(
        hwnd and _window_class(hwnd) == "notepad"
        and path.stem.casefold() in _window_title(hwnd).casefold()
    )


def _find_editor(hwnd):
    editor = None

    @_ENUM_WINDOWS_PROC
    def find(child, _):
        nonlocal editor
        if _window_class(child) in _EDITOR_CLASSES and _USER32.IsWindowVisible(child):
            editor = child
            return False
        return True

    _USER32.EnumChildWindows(hwnd, find, 0)
    return editor


def _focus_notepad(path):
    @_ENUM_WINDOWS_PROC
    def focus(hwnd, _):
        if _is_notepad(hwnd, path):
            _USER32.SetForegroundWindow(hwnd)
            return False
        return True

    _USER32.EnumWindows(focus, 0)


def _open_notepad(path):
    """Create and open an empty fixture and wait for its editor to take focus."""
    path = Path(path).resolve()
    path.touch(exist_ok=False)
    notepad = Path(os.environ["SystemRoot"]) / "System32" / "notepad.exe"
    subprocess.Popen([str(notepad), str(path)])

    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        hwnd = _USER32.GetForegroundWindow()
        if _is_notepad(hwnd, path) and _find_editor(hwnd):
            return
        _focus_notepad(path)
        time.sleep(0.1)
    raise RuntimeError(f"Notepad did not focus {path.name}. Check the interactive desktop.")


def _notepad_file():
    value = os.environ.get("AGENT_S4_NOTEPAD_FILE")
    return Path(value) if value else None


def _foreground(*, refocus=True):
    hwnd = _USER32.GetForegroundWindow()
    path = _notepad_file()
    if path is not None and not _is_notepad(hwnd, path):
        if refocus:
            _focus_notepad(path)
            hwnd = _USER32.GetForegroundWindow()
        if not _is_notepad(hwnd, path):
            raise RuntimeError(f"Bring the Notepad tab for {path.name} to the foreground.")
    if not hwnd:
        raise RuntimeError("Windows has no foreground window. Check the interactive desktop.")
    return hwnd


def _region(hwnd):
    screen_width, screen_height = pyautogui.size()
    if _notepad_file() is None:
        return 0, 0, screen_width, screen_height

    editor = _find_editor(hwnd)
    if not editor:
        raise RuntimeError("Could not find the assigned Notepad editor.")
    bounds = wintypes.RECT()
    origin = wintypes.POINT()
    if not (
        _USER32.GetClientRect(editor, ctypes.byref(bounds))
        and _USER32.ClientToScreen(editor, ctypes.byref(origin))
    ):
        raise RuntimeError("Could not read the Notepad editor bounds.")
    left, top = max(0, origin.x), max(0, origin.y)
    right = min(screen_width, origin.x + bounds.right)
    bottom = min(screen_height, origin.y + bounds.bottom)
    if left >= right or top >= bottom:
        raise RuntimeError("Move the assigned Notepad window onto the primary display.")
    return left, top, right - left, bottom - top


def get_active_window() -> str:
    """Return the title of the foreground window."""
    return _window_title(_foreground())


def open_file(path: str) -> None:
    """Open an existing file in Windows. In a Notepad task, focus the assigned document."""
    run_dir = Path(os.environ.get("AGENT_S4_RUN_DIR") or Path.cwd())
    target = (run_dir / path).resolve(strict=True)
    if not target.is_file():
        raise ValueError("Choose an existing file.")
    fixture = _notepad_file()
    if fixture is not None:
        if target != fixture:
            raise ValueError("Choose the assigned Notepad document.")
        _foreground()
        return
    os.startfile(target)


def take_screenshot(path: str = "screenshot.png") -> str:
    """Save a PNG inside the run directory and return its absolute path.

    Captures the primary display, or the visible editor in a Notepad task.
    Use a fresh filename when you want to keep more than one screenshot.
    """
    run_dir = Path(os.environ.get("AGENT_S4_RUN_DIR") or Path.cwd()).resolve()
    output = (run_dir / path).resolve()
    if output.suffix.lower() != ".png" or not output.is_relative_to(run_dir):
        raise ValueError("Choose a .png path inside the run directory.")

    hwnd = _foreground()
    region = _region(hwnd)
    image = pyautogui.screenshot(region=region)
    if _notepad_file() is not None and (_foreground(refocus=False) != hwnd or _region(hwnd) != region):
        raise RuntimeError("The Notepad window changed during screenshot capture.")
    image.save(output)
    return str(output)


def call_grounding_model(screenshot_path, target_description, max_retries=3):
    """Locate a described UI element in a PNG and return {"text": "(x,y)"}.

    Sends the screenshot to the configured vision model. The result is in pixels
    relative to the screenshot, even when it captures only the Notepad editor.
    """
    return locate(screenshot_path, target_description, max_retries)


def click_at(x: int, y: int, button: str = "left", clicks: int = 1) -> None:
    """Click once or twice at screenshot pixel coordinates with the chosen button."""
    x, y, clicks = int(x), int(y), int(clicks)
    if button not in {"left", "right", "middle"} or clicks not in {1, 2}:
        raise ValueError("Use left, right, or middle and one or two clicks.")
    if _notepad_file() is not None and button != "left":
        raise ValueError("Use the left mouse button in the Notepad editor.")

    hwnd = _foreground()
    left, top, width, height = _region(hwnd)
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("The click must be inside the screenshot area.")
    if _notepad_file() is not None and _foreground(refocus=False) != hwnd:
        raise RuntimeError("The Notepad window changed before clicking.")
    pyautogui.click(left + x, top + y, clicks=clicks, interval=0.1, button=button)


def key_press(keys: str) -> None:
    """Press a key or shortcut such as Enter, Ctrl+A, or Ctrl+S."""
    parts = [part.strip().lower() for part in keys.split("+")]
    normalized = [_KEY_NAMES.get(part, part) for part in parts]
    if not all(pyautogui.isValidKey(key) for key in normalized):
        raise ValueError(f"Unsupported key or shortcut: {keys!r}.")
    if _notepad_file() is not None and "+".join(normalized) not in _NOTEPAD_KEYS:
        raise ValueError(f"Unsupported Notepad editing key: {keys!r}.")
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
