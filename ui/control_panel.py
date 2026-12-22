"""Control panel: large square buttons shown near the tray icon on left-click (tkinter, own thread).

Tray menu rows are small and easy to miss; these buttons are big targets. The panel closes after a
button is pressed, when it loses focus, on Escape, or after a while untouched. Exit stays in the
right-click menu only, so it cannot be hit by accident here.
"""

import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass

from utils.logger import get_logger

BUTTON_SIZE = 104  # px, square
GAP = 6
COLUMNS = 3
AUTO_CLOSE_MS = 30_000
FOCUS_CHECK_MS = 120
TOAST_MS = 5_000
TOAST_BOTTOM_MARGIN = 64  # px, keeps the notice above the taskbar

_BG = "#0f172a"
_BUTTON = "#334155"
_BUTTON_HOVER = "#475569"
_BUTTON_PRESSED = "#ec4899"
_TEXT = "#f8fafc"
_TOAST_BG = "#b45309"  # amber: a warning, not a button


@dataclass
class PanelButton:
    """One button: icon glyph, label (or a function giving it, read each time the panel opens), action."""

    icon: str
    label: str | Callable[[], str]
    action: Callable[[], None]


class ControlPanel:
    """A borderless always-on-top panel of square buttons, run by its own Tk thread."""

    def __init__(self, buttons: list[PanelButton]):
        """Stores the buttons; call start() to create the Tk thread."""
        self.buttons = buttons
        self.logger = get_logger()
        self._root: tk.Tk | None = None
        self._panel: tk.Toplevel | None = None
        self._labels: list[tk.Label] = []
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._close_timer: str | None = None

    def start(self) -> None:
        """Starts the Tk thread and waits until the (hidden) panel exists."""
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="ControlPanelThread")
        self._thread.start()
        if not self._ready.wait(timeout=5.0) or not self._root:
            self.logger.error("Control panel could not be created; use the right-click menu.")

    def stop(self) -> None:
        """Ends the Tk thread (Tk objects are destroyed in their own thread)."""
        root = self._root
        if root:
            try:
                root.after(0, root.quit)
            except (tk.TclError, RuntimeError):
                pass
            del root  # the Tk thread must hold the last reference, or Tcl crashes freeing it here
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)

    def show(self) -> None:
        """Opens the panel near the mouse pointer (safe to call from any thread)."""
        root = self._root
        if not root:
            self.logger.info("Control panel is not available.")
            return
        try:
            root.after(0, self._show)
        except (tk.TclError, RuntimeError) as e:
            self.logger.error(f"Could not open the control panel: {e}")

    def toast(self, message: str, duration_ms: int = TOAST_MS) -> None:
        """Shows a small notice at the bottom right that closes itself (safe to call from any thread)."""
        root = self._root
        if not root:
            self.logger.info(f"Notice not shown (panel unavailable): {message}")
            return
        try:
            root.after(0, lambda: self._show_toast(message, duration_ms))
        except (tk.TclError, RuntimeError) as e:
            self.logger.error(f"Could not show notice: {e}")

    # --- Everything below runs on the Tk thread ---------------------------------------------------

    def _show_toast(self, message: str, duration_ms: int) -> None:
        root = self._root
        if not root:
            return
        toast = tk.Toplevel(root, bg=_TOAST_BG, padx=14, pady=10)
        toast.overrideredirect(True)  # no title bar; it does not take focus
        toast.attributes("-topmost", True)
        label = tk.Label(toast, text=f"⚠️ AI Listener\n{message}", bg=_TOAST_BG, fg=_TEXT,
                         font=("Segoe UI", 10), justify="left")
        label.pack()
        toast.update_idletasks()
        width, height = toast.winfo_reqwidth(), toast.winfo_reqheight()
        screen_w, screen_h = toast.winfo_screenwidth(), toast.winfo_screenheight()
        toast.geometry(f"+{screen_w - width - 16}+{screen_h - height - TOAST_BOTTOM_MARGIN}")
        for widget in (toast, label):
            widget.bind("<ButtonRelease-1>", lambda _e: toast.destroy())  # click closes it early
        toast.after(duration_ms, toast.destroy)

    def _run(self) -> None:
        try:
            root = tk.Tk()
            root.withdraw()
            self._build(root)
            self._root = root
        except tk.TclError as e:
            self.logger.error(f"Control panel unavailable: {e}")
            self._ready.set()
            return
        self._ready.set()
        try:
            root.mainloop()
        finally:
            # Drop every Tk reference here: Tk objects freed by another thread crash Tcl at exit.
            self._root, self._panel, self._labels, self._close_timer = None, None, [], None
            root.destroy()
            del root

    def _build(self, root: tk.Tk) -> None:
        panel = tk.Toplevel(root, bg=_BG, padx=GAP, pady=GAP)
        panel.withdraw()
        panel.overrideredirect(True)  # no title bar
        panel.attributes("-topmost", True)
        for index, button in enumerate(self.buttons):
            row, column = divmod(index, COLUMNS)
            cell = tk.Frame(panel, width=BUTTON_SIZE, height=BUTTON_SIZE, bg=_BUTTON, cursor="hand2")
            cell.grid(row=row, column=column, padx=GAP // 2, pady=GAP // 2)
            cell.pack_propagate(False)
            icon = tk.Label(cell, text=button.icon, bg=_BUTTON, fg=_TEXT, font=("Segoe UI Emoji", 22))
            icon.pack(pady=(16, 2))
            label = tk.Label(cell, text="", bg=_BUTTON, fg=_TEXT, font=("Segoe UI", 10),
                             wraplength=BUTTON_SIZE - 8, justify="center")
            label.pack()
            self._labels.append(label)
            # The whole square is the target: the frame and both labels react to the mouse.
            for widget in (cell, icon, label):
                widget.bind("<Enter>", lambda _e, c=cell: self._paint(c, _BUTTON_HOVER))
                widget.bind("<Leave>", lambda _e, c=cell: self._paint(c, _BUTTON))
                widget.bind("<ButtonPress-1>", lambda _e, c=cell: self._paint(c, _BUTTON_PRESSED))
                widget.bind("<ButtonRelease-1>", lambda _e, b=button, c=cell: self._press(b, c))
        panel.bind("<Escape>", lambda _e: self._hide())
        panel.bind("<FocusOut>", lambda _e: panel.after(FOCUS_CHECK_MS, self._hide_if_unfocused))
        self._panel = panel

    @staticmethod
    def _paint(cell: tk.Frame, colour: str) -> None:
        cell.configure(bg=colour)
        for child in cell.winfo_children():
            child.configure(bg=colour)

    def _press(self, button: PanelButton, cell: tk.Frame) -> None:
        self._paint(cell, _BUTTON)
        self._hide()
        try:
            button.action()
        except Exception as e:  # noqa: BLE001 - a failed action must not end the panel thread
            self.logger.error(f"Control panel action failed: {e}")

    def _show(self) -> None:
        panel = self._panel
        if not panel:
            return
        for button, label in zip(self.buttons, self._labels, strict=True):
            label.configure(text=button.label() if callable(button.label) else button.label)
        panel.update_idletasks()
        width, height = panel.winfo_reqwidth(), panel.winfo_reqheight()
        x, y = panel.winfo_pointerxy()
        screen_w, screen_h = panel.winfo_screenwidth(), panel.winfo_screenheight()
        # Open above the pointer when it is low on the screen (taskbar at the bottom), else below it.
        top = y - height - 16 if y > screen_h / 2 else y + 16
        left = min(max(0, x - width // 2), screen_w - width)
        panel.geometry(f"+{left}+{max(0, min(top, screen_h - height))}")
        panel.deiconify()
        panel.lift()
        panel.focus_force()
        if self._close_timer:
            panel.after_cancel(self._close_timer)
        self._close_timer = panel.after(AUTO_CLOSE_MS, self._hide)

    def _hide_if_unfocused(self) -> None:
        if self._panel and self._panel.focus_displayof() is None:
            self._hide()

    def _hide(self) -> None:
        if self._panel:
            if self._close_timer:
                self._panel.after_cancel(self._close_timer)
                self._close_timer = None
            self._panel.withdraw()
