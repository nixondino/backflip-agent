"""Asks Windows about its windows: which is active, where it is, what is on top."""
import ctypes
import os
import sys
import time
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
        (user32.PostMessageW, w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
        (user32.IsIconic, w.BOOL, [w.HWND]),
        (user32.ShowWindow, w.BOOL, [w.HWND, ctypes.c_int]),
        (user32.mouse_event, None, [w.DWORD, w.DWORD, w.DWORD, w.DWORD, ctypes.c_size_t]),
        (user32.keybd_event, None, [w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t]),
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
        (kernel32.CreateMutexW, w.HANDLE, [ctypes.c_void_p, w.BOOL, w.LPCWSTR]),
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


def set_app_id():
    """Gives Backflip its own taskbar button and icon instead of Python's."""
    if ON_WINDOWS:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Backflip.Agent")


def already_open():
    """True if Backflip is running already. Brings that window forward."""
    if not ON_WINDOWS:
        return False
    kernel32.CreateMutexW(None, False, "Local\\BackflipAgent")  # kept until this program ends
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return False
    for window in open_windows():
        if window.title == "Backflip" and window.process.lower() in ("backflip.exe", "pythonw.exe", "python.exe"):
            focus(window)
            break
    return True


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
    return _describe(hwnd)


def _describe(hwnd):
    title = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
    user32.GetWindowTextW(hwnd, title, len(title))
    pid = _pid(hwnd)
    process = _process_name(pid)
    if process is None:
        return None
    return WindowInfo(title.value, process, hwnd, pid, _rect(hwnd))


def open_windows():
    """Every app window except our own, the most recently used first."""
    found = []

    def visit(hwnd, _):
        hidden = w.DWORD()  # Windows keeps some closed apps as invisible "cloaked" windows
        dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(hidden), ctypes.sizeof(hidden))
        if (user32.IsWindowVisible(hwnd) and not hidden.value and user32.GetWindowTextLengthW(hwnd)
                and not user32.GetWindow(hwnd, 4) and _pid(hwnd) != os.getpid()):
            found.append(hwnd)
        return True

    if ON_WINDOWS:
        user32.EnumWindows(ENUM(visit), 0)
    return [info for info in map(_describe, found) if info and info.title != "Program Manager"]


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
    """Brings a window to the front. Returns True if it worked.

    Windows ignores this from a program that has had no recent input, and just
    flashes the taskbar button. A mouse event that does nothing counts as input,
    and so does a tap of the Alt key, which is only used if that was not enough.
    """
    if user32.IsIconic(window.hwnd):
        user32.ShowWindow(window.hwnd, 9)  # restore
    for unlock in (lambda: None, lambda: user32.mouse_event(1, 0, 0, 0, 0),
                   lambda: (user32.keybd_event(0x12, 0, 0, 0), user32.keybd_event(0x12, 0, 2, 0))):
        unlock()
        user32.SetForegroundWindow(window.hwnd)
        time.sleep(0.1)
        if user32.GetForegroundWindow() == window.hwnd:
            return True
    return False


def bring_forward(hwnd):
    """For our own window or question, which must have the keyboard."""
    if ON_WINDOWS:
        user32.SetForegroundWindow(hwnd)


def close(window):
    """Asks a window to close, like its X button. It can still ask about unsaved work."""
    user32.PostMessageW(window.hwnd, 0x10, 0, 0)  # WM_CLOSE


def go_to_last_used():
    """Brings the user's own window forward. After ours is minimised, Windows can
    leave it as the active one even though it cannot be seen."""
    for window in open_windows():
        if not user32.IsIconic(window.hwnd):
            return focus(window)
    return False


def float_over(tk_window, click_through=False):
    """For our own pop-ups: they never become the active window, and they stay
    out of the pictures the agent takes."""
    if not ON_WINDOWS:
        return
    tk_window.update_idletasks()
    float_handle(user32.GetAncestor(tk_window.winfo_id(), 2), click_through)


def float_handle(hwnd, click_through=False):
    """The same, for a window that was not made with tkinter."""
    if not ON_WINDOWS:
        return
    style = user32.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80  # no activate, no taskbar button
    if click_through:
        style |= 0x80000 | 0x20  # layered, and invisible to the mouse
    user32.SetWindowLongW(hwnd, -20, style)
    user32.SetWindowDisplayAffinity(hwnd, 0x11)
