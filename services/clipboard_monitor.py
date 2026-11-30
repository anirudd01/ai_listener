"""Background clipboard monitor service detecting copy events, including re-copies of the same text."""

import ctypes
import threading
import time
from collections.abc import Callable

import pyperclip

from utils.logger import get_logger

# A re-copy of identical text within this window is treated as one copy (e.g. a double Ctrl+C
# or an app that writes the clipboard twice). After it, a re-copy replays the text.
REPEAT_COPY_DEBOUNCE_SECONDS = 3.0


def _clipboard_sequence_number() -> int:
    """Returns the Windows clipboard sequence number, or 0 when it is unavailable.

    The number increases on every clipboard write, even when the same text is copied again,
    and reading it does not open the clipboard.
    """
    try:
        return int(ctypes.windll.user32.GetClipboardSequenceNumber())
    except (AttributeError, OSError):
        return 0


class ClipboardMonitor:
    """Monitors system clipboard for copy events and triggers processing callbacks."""

    def __init__(
        self,
        on_text_copied: Callable[[str], None],
        min_length: int = 50,
        poll_interval: float = 1.0
    ):
        """Initializes monitor callback, minimum text length filter, and polling frequency."""
        self.on_text_copied = on_text_copied
        self.min_length = min_length
        self.poll_interval = poll_interval
        self.logger = get_logger()

        self._running = False
        self._monitoring_active = True
        self._thread: threading.Thread | None = None
        self._last_sequence: int | None = None
        self._last_content: str = ""
        self._last_accepted_text: str = ""
        self._last_accepted_at: float = 0.0

    def start(self) -> None:
        """Starts background clipboard polling thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="ClipboardMonitorThread")
        self._thread.start()
        self.logger.info("Clipboard monitor service started.")

    def stop(self) -> None:
        """Stops background clipboard polling thread."""
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.logger.info("Clipboard monitor service stopped.")

    def pause_monitoring(self) -> None:
        """Pauses clipboard change detection."""
        self._monitoring_active = False
        self.logger.info("Clipboard monitoring paused.")

    def resume_monitoring(self) -> None:
        """Resumes clipboard change detection."""
        self._monitoring_active = True
        self.logger.info("Clipboard monitoring resumed.")

    def is_monitoring(self) -> bool:
        """Returns monitoring state flag."""
        return self._monitoring_active

    def _poll_loop(self) -> None:
        """Internal polling thread loop detecting copy events."""
        while self._running:
            if self._monitoring_active:
                try:
                    self._poll_once()
                except Exception as e:
                    self.logger.error(f"Error accessing clipboard: {e}")
            time.sleep(self.poll_interval)

    def _poll_once(self) -> None:
        """Checks the clipboard once and forwards a copy event when one happened."""
        sequence = _clipboard_sequence_number()
        if sequence and sequence == self._last_sequence:
            return  # Nothing was copied since the last successful read.

        text = pyperclip.paste()  # Raises when the clipboard cannot be opened; retried next poll.
        self._last_sequence = sequence

        # Without a sequence number, fall back to detecting changed text only.
        if not sequence and (not text or text == self._last_content):
            return
        self._last_content = text

        text_clean = (text or "").strip()
        if not text_clean:
            return  # Non-text copy (image, files) or empty clipboard.
        if len(text_clean) < self.min_length:
            self.logger.info(f"Ignored short content ({len(text_clean)} < {self.min_length} chars).")
            return

        now = time.monotonic()
        is_repeat = text_clean == self._last_accepted_text
        if is_repeat and now - self._last_accepted_at < REPEAT_COPY_DEBOUNCE_SECONDS:
            self.logger.info("Ignored repeat copy within the debounce window.")
            return

        self._last_accepted_text = text_clean
        self._last_accepted_at = now
        if is_repeat:
            self.logger.info(f"Same text copied again ({len(text_clean)} chars); replaying.")
        else:
            self.logger.info(f"New valid clipboard content detected ({len(text_clean)} chars).")
        self.on_text_copied(text_clean)
