"""Cross-platform audio player service utilizing Pygame mixer for playback and controls."""

import threading
import time
from collections.abc import Callable
from pathlib import Path

import pygame

from utils.logger import get_logger

# How often playback checks whether the track has ended; a stop request wakes it immediately.
PLAYBACK_CHECK_SECONDS = 0.1

# A clip still "playing" this long after its own length (pauses not counted) is stuck: the sound
# library stopped moving, usually after the Windows sound output changed. Seen 2026-12-22.
STALL_GRACE_SECONDS = 5.0
# Most playing time one check can add (checks run every PLAYBACK_CHECK_SECONDS).
MAX_CHECK_STEP_SECONDS = 1.0
# OpenAI TTS MP3 is 128 kbit/s; used only when the clip length cannot be read.
FALLBACK_BYTES_PER_SECOND = 16_000
# Restart the sound system and replay a stuck clip once. Off for now: a stall is only logged and
# shown, so the user can see how often it happens before the app acts on it.
AUTO_RECOVER_STALLED_PLAYBACK = False

STALL_MESSAGE = "Playback is stuck. Please restart AI Listener."


class AudioPlayer:
    """Manages audio playback, queue processing state, and pause/resume/stop controls."""

    def __init__(self):
        """Initializes Pygame mixer audio subsystem."""
        self.logger = get_logger()
        self._lock = threading.Lock()
        self._is_paused = False
        self._stop_event = threading.Event()
        self._current_file: Path | None = None
        # Called with a short message when playback gets stuck (set by main to show a pop-up).
        self.on_stall: Callable[[str], None] | None = None

        try:
            pygame.mixer.init()
            self.logger.info("Audio player initialized successfully with pygame.mixer.")
        except pygame.error as e:
            self.logger.error(f"Failed to initialize audio mixer: {e}")

    def play_file(self, file_path: Path, _is_retry: bool = False) -> bool:
        """Plays specified MP3 audio file and blocks until completed or interrupted."""
        with self._lock:
            self._is_paused = False
            self._stop_event.clear()
            self._current_file = file_path

        if not file_path.exists():
            self.logger.error(f"Audio file not found: {file_path}")
            return False

        try:
            clip_seconds = self._clip_seconds(file_path)
            self.logger.info(f"Playing audio: {file_path.name}")
            pygame.mixer.music.load(str(file_path))
            pygame.mixer.music.play()

            played = 0.0  # seconds spent playing, pauses not counted
            last_check = time.monotonic()
            stall_reported = False
            while pygame.mixer.music.get_busy() or self._is_paused:
                if self._stop_event.wait(PLAYBACK_CHECK_SECONDS):
                    pygame.mixer.music.stop()
                    break
                now = time.monotonic()
                if not self._is_paused:
                    # Capped: monotonic time keeps counting while the PC sleeps, which is not a stall.
                    played += min(now - last_check, MAX_CHECK_STEP_SECONDS)
                last_check = now
                if not stall_reported and played > clip_seconds + STALL_GRACE_SECONDS:
                    stall_reported = True
                    self._report_stall(file_path, clip_seconds, played)
                    if AUTO_RECOVER_STALLED_PLAYBACK and not _is_retry:
                        self._restart_mixer()
                        return self.play_file(file_path, _is_retry=True)

            return not self._stop_event.is_set()
        except (pygame.error, OSError) as e:
            self.logger.error(f"Playback error for file {file_path.name}: {e}")
            return False

    def _clip_seconds(self, file_path: Path) -> float:
        """Length of the clip in seconds (decoded, ~10 ms); estimated from the file size if that fails."""
        try:
            return pygame.mixer.Sound(str(file_path)).get_length()
        except (pygame.error, OSError) as e:
            self.logger.debug(f"Clip length unreadable, estimating from size: {e}")
            return file_path.stat().st_size / FALLBACK_BYTES_PER_SECOND

    def _report_stall(self, file_path: Path, clip_seconds: float, played: float) -> None:
        """Logs a stuck clip and tells the user (once per clip)."""
        action = "restarting the sound system and replaying it" if AUTO_RECOVER_STALLED_PLAYBACK else (
            "still waiting; restart the app, or press Stop or Skip")
        self.logger.warning(
            f"Playback stuck: {file_path.name} is {clip_seconds:.1f}s long but has been playing for "
            f"{played:.1f}s; {action}.")
        if self.on_stall:
            try:
                self.on_stall(STALL_MESSAGE)
            except Exception as e:  # noqa: BLE001 - a failed pop-up must not end playback
                self.logger.error(f"Could not show the stuck-playback notice: {e}")

    def _restart_mixer(self) -> None:
        """Shuts the sound system down and starts it again (used only when AUTO_RECOVER_STALLED_PLAYBACK)."""
        try:
            pygame.mixer.music.stop()
            pygame.mixer.quit()
            pygame.mixer.init()
            self.logger.info("Sound system restarted after stuck playback.")
        except pygame.error as e:
            self.logger.error(f"Could not restart the sound system: {e}")

    def pause(self) -> None:
        """Pauses currently playing audio stream."""
        with self._lock:
            if pygame.mixer.music.get_busy() and not self._is_paused:
                pygame.mixer.music.pause()
                self._is_paused = True
                self.logger.info("Audio playback paused.")

    def resume(self) -> None:
        """Resumes paused audio stream."""
        with self._lock:
            if self._is_paused:
                pygame.mixer.music.unpause()
                self._is_paused = False
                self.logger.info("Audio playback resumed.")

    def toggle_pause(self) -> None:
        """Toggles between pause and resume states."""
        if self._is_paused:
            self.resume()
        else:
            self.pause()

    def stop(self) -> None:
        """Stops current audio playback immediately."""
        with self._lock:
            self._stop_event.set()
            self._is_paused = False
            try:
                pygame.mixer.music.stop()
            except pygame.error as e:
                self.logger.debug(f"Mixer stop skipped: {e}")
            self.logger.info("Audio playback stopped.")

    def is_playing(self) -> bool:
        """Checks if audio is currently playing."""
        return pygame.mixer.music.get_busy() and not self._is_paused

    def is_paused(self) -> bool:
        """Returns True if audio playback is currently paused."""
        return self._is_paused

    def get_current_file(self) -> Path | None:
        """Returns path of the current audio file being played."""
        return self._current_file
