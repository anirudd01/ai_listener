"""Event-driven clipboard monitor: reacts to Windows clipboard-change notifications.

A hidden window registered with AddClipboardFormatListener receives WM_CLIPBOARDUPDATE on every
clipboard change, so there is no polling. The same window receives WM_ENDSESSION when Windows shuts
down, restarts or signs out, which lets the app log it and stop cleanly.
"""

import ctypes
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

import pyperclip

from services.speech_filters import describe_path_copy
from utils.logger import get_logger

# A re-copy of identical text within this window counts as one copy (a double Ctrl+C).
REPEAT_COPY_DEBOUNCE_SECONDS = 3.0
# Tools such as Wispr Flow put text on the clipboard, paste it, then put the previous clipboard
# back. A change back to the text from before the last change, this soon after it, is that restore.
RESTORE_WINDOW_SECONDS = 5.0
# Some restores come much later (15-60 s) or after several changes (logs 2026-12-14 to 12-19). Text
# seen on the clipboard this recently, written back by a program other than the one in front (so not
# the user's own copy), is also a restore. The user's own re-copy of it is still read.
RECENT_TEXT_SECONDS = 300.0
RECENT_TEXT_LIMIT = 30
# Retry a failed clipboard read (another app may still hold the clipboard) this often, this many times.
READ_RETRY_MS = 250
READ_RETRY_LIMIT = 8
# Re-check this soon when a read looks unfinished (empty, or the clipboard changed while reading).
SETTLE_RETRY_MS = 50
# Clipboard format that tells AI Listener to ignore a write (used by the tests, so a running app
# does not read test text aloud). Any program can register and set it.
IGNORE_MARKER_FORMAT = "AIListener.IgnoreThisCopy"

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_TIMER = 0x0113
WM_CLIPBOARDUPDATE = 0x031D
WM_APP_CHECK = 0x8001  # WM_APP + 1: read the clipboard now (startup, resume)
RETRY_TIMER_ID = 1


class CopyFilter:
    """Decides whether a clipboard change should be read aloud. Pure logic, no Windows calls."""

    def __init__(
        self,
        min_length: int,
        debounce_seconds: float = REPEAT_COPY_DEBOUNCE_SECONDS,
        restore_window_seconds: float = RESTORE_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        """Sets the length filter, timing windows and clock (injectable for tests)."""
        self.min_length = min_length
        self.debounce_seconds = debounce_seconds
        self.restore_window_seconds = restore_window_seconds
        self.clock = clock
        self._previous: tuple[str, float] | None = None  # last clipboard text seen, and when
        self._before_previous: str | None = None  # the clipboard text before that
        self._recent: dict[str, float] = {}  # clipboard texts seen lately -> when last seen
        self._last_accepted_text = ""
        self._last_accepted_at = 0.0

    def decide(self, text: str | None, background_write: bool = False) -> tuple[bool, str]:
        """Returns (read it aloud?, reason) for one clipboard change, and records the change.

        background_write: the change was written by a program other than the one in front (or by
        no window at all), so it is not the user's own copy.
        """
        now = self.clock()
        current = (text or "").strip()
        previous, before_previous = self._previous, self._before_previous
        self._before_previous = previous[0] if previous else None
        self._previous = (current, now)
        seen_recently = self._remember(current, now)

        if not current:
            return False, "empty or non-text clipboard"
        if (
            previous is not None
            and before_previous is not None
            and current == before_previous
            and current != previous[0]
            and now - previous[1] < self.restore_window_seconds
        ):
            return False, "clipboard restored to its previous text by another app"
        if background_write and seen_recently:
            return False, "earlier clipboard text written back by a background app"
        if len(current) < self.min_length and describe_path_copy(current) is None:
            return False, f"short content ({len(current)} < {self.min_length} chars)"

        is_repeat = current == self._last_accepted_text
        if is_repeat and now - self._last_accepted_at < self.debounce_seconds:
            return False, "repeat copy within the debounce window"
        self._last_accepted_text = current
        self._last_accepted_at = now
        return True, "replay" if is_repeat else "new"

    def _remember(self, current: str, now: float) -> bool:
        """Records the text as seen now; returns whether it was seen within RECENT_TEXT_SECONDS."""
        for old, seen_at in list(self._recent.items()):
            if now - seen_at >= RECENT_TEXT_SECONDS:
                del self._recent[old]
        seen_recently = current in self._recent
        if current:
            self._recent.pop(current, None)
            self._recent[current] = now  # newest last
            while len(self._recent) > RECENT_TEXT_LIMIT:
                del self._recent[next(iter(self._recent))]
        return seen_recently


def _win32_functions():
    """Loads the user32/kernel32 functions used here, with explicit signatures."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "DefWindowProcW": (wintypes.LPARAM, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
        "RegisterClassW": (wintypes.ATOM, [ctypes.c_void_p]),
        "UnregisterClassW": (wintypes.BOOL, [wintypes.LPCWSTR, wintypes.HINSTANCE]),
        "CreateWindowExW": (wintypes.HWND, [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]),
        "DestroyWindow": (wintypes.BOOL, [wintypes.HWND]),
        "AddClipboardFormatListener": (wintypes.BOOL, [wintypes.HWND]),
        "RemoveClipboardFormatListener": (wintypes.BOOL, [wintypes.HWND]),
        "GetClipboardSequenceNumber": (wintypes.DWORD, []),
        "IsClipboardFormatAvailable": (wintypes.BOOL, [wintypes.UINT]),
        "RegisterClipboardFormatW": (wintypes.UINT, [wintypes.LPCWSTR]),
        "GetMessageW": (wintypes.BOOL, [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]),
        "TranslateMessage": (wintypes.BOOL, [ctypes.POINTER(wintypes.MSG)]),
        "DispatchMessageW": (wintypes.LPARAM, [ctypes.POINTER(wintypes.MSG)]),
        "PostMessageW": (wintypes.BOOL, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
        "PostQuitMessage": (None, [ctypes.c_int]),
        "SetTimer": (ctypes.c_size_t, [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]),
        "KillTimer": (wintypes.BOOL, [wintypes.HWND, ctypes.c_size_t]),
        "GetClipboardOwner": (wintypes.HWND, []),
        "GetForegroundWindow": (wintypes.HWND, []),
        "GetWindowThreadProcessId": (wintypes.DWORD, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]),
    }
    for name, (restype, argtypes) in signatures.items():
        func = getattr(user32, name)
        func.restype, func.argtypes = restype, argtypes
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    for name in ("Process32FirstW", "Process32NextW"):
        func = getattr(kernel32, name)
        func.restype, func.argtypes = wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    return user32, kernel32


class _ProcessEntry(ctypes.Structure):
    """PROCESSENTRY32W, for reading each process's parent."""

    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
    ]


TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
# Apps built on WebView2 (Teams, new Outlook, WhatsApp) copy from a msedgewebview2.exe child process,
# one or two levels below the app's window process (checked 2026-12-22).
OWNER_ANCESTOR_LEVELS = 4


def is_same_app(owner_pid: int, front_pid: int, parents: dict[int, int]) -> bool:
    """True if the clipboard owner is the app in front or runs under it (a few levels of child process)."""
    pid = owner_pid
    for _ in range(OWNER_ANCESTOR_LEVELS + 1):
        if not pid:
            return False
        if pid == front_pid:
            return True
        pid = parents.get(pid, 0)
    return False


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


WNDPROC = ctypes.WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    """Win32 WNDCLASSW structure."""

    _fields_ = [
        ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class ClipboardMonitor:
    """Listens for clipboard changes and forwards copies that should be read aloud."""

    def __init__(
        self,
        on_text_copied: Callable[[str], None],
        min_length: int = 50,
        on_session_end: Callable[[], None] | None = None,
        honor_ignore_marker: bool = True,
    ):
        """Initializes the copy callback, length filter, session-end callback and ignore-marker handling."""
        self.on_text_copied = on_text_copied
        self.on_session_end = on_session_end
        self.honor_ignore_marker = honor_ignore_marker
        self.filter = CopyFilter(min_length)
        self.logger = get_logger()

        self._monitoring_active = True
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._hwnd: int | None = None
        self._last_sequence: int | None = None
        self._read_retries = 0
        self._user32, self._kernel32 = _win32_functions()
        self._ignore_format = self._user32.RegisterClipboardFormatW(IGNORE_MARKER_FORMAT)
        self._wndproc = WNDPROC(self._window_proc)  # keep a reference so it is not garbage-collected
        self._class_name = f"AIListenerClipboard{id(self)}"

    def start(self) -> None:
        """Starts the listener thread and waits until its window exists."""
        if self._thread and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._message_loop, daemon=True, name="ClipboardMonitorThread")
        self._thread.start()
        if not self._ready.wait(timeout=5.0) or not self._hwnd:
            self.logger.error("Clipboard listener window could not be created; clipboard monitoring is off.")
            return
        self.logger.info("Clipboard monitor service started (event-driven).")

    def stop(self) -> None:
        """Closes the listener window, which ends its message loop."""
        if self._hwnd:
            self._user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self.logger.info("Clipboard monitor service stopped.")

    def pause_monitoring(self) -> None:
        """Pauses clipboard change detection."""
        self._monitoring_active = False
        self.logger.info("Clipboard monitoring paused.")

    def resume_monitoring(self) -> None:
        """Resumes clipboard change detection and reads anything copied while paused."""
        self._monitoring_active = True
        self.logger.info("Clipboard monitoring resumed.")
        if self._hwnd:
            self._user32.PostMessageW(self._hwnd, WM_APP_CHECK, 0, 0)

    def is_monitoring(self) -> bool:
        """Returns monitoring state flag."""
        return self._monitoring_active

    def _message_loop(self) -> None:
        """Creates the hidden listener window and pumps its messages until it is closed."""
        user32 = self._user32
        hinstance = self._kernel32.GetModuleHandleW(None)
        wndclass = WNDCLASSW(lpfnWndProc=self._wndproc, hInstance=hinstance, lpszClassName=self._class_name)
        try:
            if not user32.RegisterClassW(ctypes.byref(wndclass)):
                self.logger.error(f"RegisterClassW failed (error {ctypes.get_last_error()}).")
                return
            # A hidden top-level window (not message-only) so that it also receives WM_ENDSESSION.
            hwnd = user32.CreateWindowExW(0, self._class_name, "AI Listener clipboard", 0, 0, 0, 0, 0,
                                          None, None, hinstance, None)
            if not hwnd or not user32.AddClipboardFormatListener(hwnd):
                self.logger.error(f"Clipboard listener setup failed (error {ctypes.get_last_error()}).")
                if hwnd:
                    user32.DestroyWindow(hwnd)
                return
            self._hwnd = hwnd
            self._ready.set()
            user32.PostMessageW(hwnd, WM_APP_CHECK, 0, 0)  # read what is on the clipboard at startup

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._hwnd = None
            self._ready.set()
            user32.UnregisterClassW(self._class_name, hinstance)

    def _window_proc(self, hwnd, msg, wparam, lparam):
        """Handles listener window messages."""
        try:
            if msg in (WM_CLIPBOARDUPDATE, WM_APP_CHECK):
                self._read_retries = 0
                self._check_clipboard(hwnd)
                return 0
            if msg == WM_TIMER and wparam == RETRY_TIMER_ID:
                self._user32.KillTimer(hwnd, RETRY_TIMER_ID)
                self._check_clipboard(hwnd)
                return 0
            if msg == WM_QUERYENDSESSION:
                return 1  # never block a Windows shutdown
            if msg == WM_ENDSESSION:
                if wparam:
                    self.logger.info("Windows is ending the session (shutdown, restart or sign-out).")
                    if self.on_session_end:
                        self.on_session_end()
                return 0
            if msg == WM_CLOSE:
                self._user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._user32.RemoveClipboardFormatListener(hwnd)
                self._user32.PostQuitMessage(0)
                return 0
        except Exception as e:  # noqa: BLE001 - an exception must never escape into Windows' callback
            self.logger.error(f"Clipboard listener error: {e}")
            return 0
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _retry_later(self, hwnd, delay_ms: int) -> bool:
        """Schedules another clipboard check; returns False once the retry limit is used up."""
        if self._read_retries >= READ_RETRY_LIMIT:
            return False
        self._read_retries += 1
        self._user32.SetTimer(hwnd, RETRY_TIMER_ID, delay_ms, None)
        return True

    def _check_clipboard(self, hwnd) -> None:
        """Reads the clipboard after a change and forwards it when the filter accepts it."""
        if not self._monitoring_active:
            return
        sequence = self._user32.GetClipboardSequenceNumber()
        if sequence and sequence == self._last_sequence:
            return  # already handled this change
        if self.honor_ignore_marker and self._user32.IsClipboardFormatAvailable(self._ignore_format):
            self._last_sequence = sequence
            self.logger.info("Ignored clipboard change marked as not for AI Listener.")
            return
        try:
            text = pyperclip.paste()
        except pyperclip.PyperclipException as e:
            self.logger.error(f"Error accessing clipboard: {e}")
            self._retry_later(hwnd, READ_RETRY_MS)
            return

        # Empty text, or a newer change since we started, can mean we read in the middle of another
        # program's write (cleared but not yet filled). Look again shortly instead of losing the copy.
        unsettled = not (text or "").strip() or self._user32.GetClipboardSequenceNumber() != sequence
        if unsettled and self._retry_later(hwnd, SETTLE_RETRY_MS):
            return
        self._last_sequence = sequence

        background, source = self._clipboard_writer()
        accept, reason = self.filter.decide(text, background_write=background)
        length = len((text or "").strip())
        if not accept:
            if length:
                self.logger.info(f"Ignored clipboard change: {reason} ({source}).")
            return
        if reason == "replay":
            self.logger.info(f"Same text copied again ({length} chars, {source}); replaying.")
        else:
            self.logger.info(f"New valid clipboard content detected ({length} chars, {source}).")
        self.on_text_copied(text.strip())

    def _window_pid(self, hwnd) -> int:
        """Returns the id of the process that owns a window (0 for no window)."""
        if not hwnd:
            return 0
        pid = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def _process_name(self, pid: int) -> str:
        """Returns a process's executable name, or 'none' / 'pid N' when it cannot be read."""
        if not pid:
            return "none"
        handle = self._kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return f"pid {pid}"
        try:
            buffer = ctypes.create_unicode_buffer(520)
            size = wintypes.DWORD(len(buffer))
            if not self._kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return f"pid {pid}"
            return buffer.value.rsplit("\\", 1)[-1]
        finally:
            self._kernel32.CloseHandle(handle)

    def _parent_pids(self) -> dict[int, int]:
        """Maps every running process id to its parent's id (one snapshot, a few ms)."""
        snapshot = self._kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == INVALID_HANDLE_VALUE:
            return {}
        parents: dict[int, int] = {}
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(_ProcessEntry)
            more = self._kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                parents[entry.th32ProcessID] = entry.th32ParentProcessID
                more = self._kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            self._kernel32.CloseHandle(snapshot)
        return parents

    def _clipboard_writer(self) -> tuple[bool, str]:
        """Returns (written in the background?, 'from X, in front Y') for the current clipboard.

        The user's own copy is written by the program in front, or by a child process of it (WebView2
        apps). A write by another program, or by no window at all (as clipboard-restoring tools do),
        is a background write.
        """
        try:
            owner_pid = self._window_pid(self._user32.GetClipboardOwner())
            front_pid = self._window_pid(self._user32.GetForegroundWindow())
            if not owner_pid:
                background = True
            elif owner_pid == front_pid:
                background = False
            else:
                background = not is_same_app(owner_pid, front_pid, self._parent_pids())
            source = f"from {self._process_name(owner_pid)}, in front {self._process_name(front_pid)}"
        except Exception as e:  # noqa: BLE001 - writer details are a hint; never lose the copy over them
            return False, f"writer unknown: {e}"
        return background, source
