"""Asks Windows about its windows: which is active, where it is, what is on top."""
import ctypes
import os
import sys
from dataclasses import dataclass

ON_WINDOWS = sys.platform == "win32"


@dataclass(frozen=True)
class WindowInfo:
    title: str
    process: str
    hwnd: int = 0
    pid: int = 0
    rect: tuple = (0, 0, 0, 0)  # left, top, right, bottom, in real pixels


if ON_WINDOWS:
    from ctypes import wintypes as w

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    for func, result, args in (
        (user32.GetForegroundWindow, w.HWND, []),
        (user32.SetForegroundWindow, w.BOOL, [w.HWND]),
        (user32.GetWindowTextLengthW, ctypes.c_int, [w.HWND]),
        (user32.GetWindowTextW, ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
        (user32.GetClassNameW, ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
        (user32.GetWindowThreadProcessId, w.DWORD, [w.HWND, ctypes.POINTER(w.DWORD)]),
        (user32.GetWindowRect, w.BOOL, [w.HWND, ctypes.POINTER(w.RECT)]),
        (user32.IsWindowVisible, w.BOOL, [w.HWND]),
        (user32.GetWindow, w.HWND, [w.HWND, w.UINT]),
        (user32.GetAncestor, w.HWND, [w.HWND, w.UINT]),
        (user32.WindowFromPoint, w.HWND, [w.POINT]),
        (user32.EnumWindows, w.BOOL, [ENUM, w.LPARAM]),
        (user32.GetWindowLongW, ctypes.c_long, [w.HWND, ctypes.c_int]),
        (user32.SetWindowLongW, ctypes.c_long, [w.HWND, ctypes.c_int, ctypes.c_long]),
        (user32.SetWindowDisplayAffinity, w.BOOL, [w.HWND, w.DWORD]),
        (kernel32.OpenProcess, w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
        (kernel32.QueryFullProcessImageNameW, w.BOOL,
         [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]),
        (kernel32.CloseHandle, w.BOOL, [w.HANDLE]),
        (dwmapi.DwmGetWindowAttribute, ctypes.c_long, [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]),
    ):
        func.restype, func.argtypes = result, args


def set_dpi_aware():
    """Makes mouse positions real pixels. Must run before any window opens."""
    if not ON_WINDOWS:
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        ctypes.windll.user32.SetProcessDPIAware()


def _pid(hwnd):
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _process_name(pid):
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        path = ctypes.create_unicode_buffer(1024)
        size = w.DWORD(len(path))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return None
        return os.path.basename(path.value)
    finally:
        kernel32.CloseHandle(handle)


def _rect(hwnd):
    rect = w.RECT()
    # The plain window rectangle includes an invisible border, so ask DWM first.
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return (rect.left, rect.top, rect.right, rect.bottom)


def active_window():
    """Returns the active window, or None if Windows will not say."""
    hwnd = user32.GetForegroundWindow() if ON_WINDOWS else None
    if not hwnd:
        return None
    title = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
    user32.GetWindowTextW(hwnd, title, len(title))
    pid = _pid(hwnd)
    process = _process_name(pid)
    if process is None:
        return None
    return WindowInfo(title.value, process, hwnd, pid, _rect(hwnd))


def popups_of(window):
    """Menus and drop-downs of this window that are windows of their own."""
    found = []

    def visit(hwnd, _):
        if hwnd != window.hwnd and user32.IsWindowVisible(hwnd) and _pid(hwnd) == window.pid:
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, 64)
            if user32.GetWindow(hwnd, 4) == window.hwnd or name.value == "#32768":  # 4 = owner
                found.append(hwnd)
        return True

    user32.EnumWindows(ENUM(visit), 0)
    return found


def pid_at(x, y):
    """Which program owns the pixel at this point."""
    hwnd = user32.WindowFromPoint(w.POINT(int(x), int(y)))
    return _pid(user32.GetAncestor(hwnd, 2)) if hwnd else None  # 2 = top-level window


def focus(window):
    user32.SetForegroundWindow(window.hwnd)


def float_over(tk_window, click_through=False):
    """For our own pop-ups: they never become the active window, and they stay
    out of the pictures the agent takes."""
    if not ON_WINDOWS:
        return
    tk_window.update_idletasks()
    hwnd = user32.GetAncestor(tk_window.winfo_id(), 2)
    style = user32.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80  # no activate, no taskbar button
    if click_through:
        style |= 0x80000 | 0x20  # layered, and invisible to the mouse
    user32.SetWindowLongW(hwnd, -20, style)
    user32.SetWindowDisplayAffinity(hwnd, 0x11)
