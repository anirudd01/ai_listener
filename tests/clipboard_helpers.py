"""Writes text to the Windows clipboard with AI Listener's ignore marker.

A running AI Listener skips marked writes, so the live tests do not make it read test text, or the
user's restored clipboard, aloud. The monitor under test is created with honor_ignore_marker=False.
"""

import ctypes
import threading
from ctypes import wintypes

from services.clipboard_monitor import IGNORE_MARKER_FORMAT

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
HWND_MESSAGE = -3

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
for _name, _restype, _argtypes in (
    ("OpenClipboard", wintypes.BOOL, [wintypes.HWND]),
    ("EmptyClipboard", wintypes.BOOL, []),
    ("CloseClipboard", wintypes.BOOL, []),
    ("SetClipboardData", wintypes.HANDLE, [wintypes.UINT, wintypes.HANDLE]),
    ("RegisterClipboardFormatW", wintypes.UINT, [wintypes.LPCWSTR]),
    ("CreateWindowExW", wintypes.HWND, [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]),
    ("DestroyWindow", wintypes.BOOL, [wintypes.HWND]),
):
    _func = getattr(_user32, _name)
    _func.restype, _func.argtypes = _restype, _argtypes
for _name, _restype, _argtypes in (
    ("GlobalAlloc", wintypes.HGLOBAL, [wintypes.UINT, ctypes.c_size_t]),
    ("GlobalLock", wintypes.LPVOID, [wintypes.HGLOBAL]),
    ("GlobalUnlock", wintypes.BOOL, [wintypes.HGLOBAL]),
):
    _func = getattr(_kernel32, _name)
    _func.restype, _func.argtypes = _restype, _argtypes


def _global_copy(data: bytes) -> int:
    handle = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    pointer = _kernel32.GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    _kernel32.GlobalUnlock(handle)
    return handle


def copy_marked(text: str) -> None:
    """Puts text on the clipboard together with the ignore marker, in one clipboard write."""
    # The clipboard must be opened with an owner window: after OpenClipboard(NULL), EmptyClipboard
    # leaves no owner and SetClipboardData fails (documented Win32 behaviour).
    owner = _user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, HWND_MESSAGE, None, None, None)
    if not owner:
        raise OSError(f"could not create clipboard owner window (error {ctypes.get_last_error()})")
    try:
        waiter = threading.Event()
        for _ in range(100):  # another program may hold the clipboard briefly
            if _user32.OpenClipboard(owner):
                break
            waiter.wait(0.01)
        else:
            raise OSError("could not open the clipboard")
        try:
            _user32.EmptyClipboard()
            text_data = _global_copy(text.encode("utf-16-le") + b"\x00\x00")
            marker = _user32.RegisterClipboardFormatW(IGNORE_MARKER_FORMAT)
            if not _user32.SetClipboardData(CF_UNICODETEXT, text_data):
                raise OSError(f"SetClipboardData(text) failed (error {ctypes.get_last_error()})")
            if not _user32.SetClipboardData(marker, _global_copy(b"\x01")):
                raise OSError(f"SetClipboardData(marker) failed (error {ctypes.get_last_error()})")
        finally:
            _user32.CloseClipboard()
    finally:
        _user32.DestroyWindow(owner)
