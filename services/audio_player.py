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
# Recover a stuck clip by switching the sound output, as the user does by hand (speakers and back to
# the headset fixed it on 2026-12-22): reopen the default output and replay the clip; if it sticks
# again, try each other output in turn and stay on the first that works until the app restarts.
# Off for now: a stall is only logged and shown, so the user can see how often it happens first.
AUTO_RECOVER_STALLED_PLAYBACK = False

STALL_MESSAGE = "Playback is stuck. Please restart AI Listener."
RECOVERING_MESSAGE = "Playback was stuck; switching the sound output."

_DONE, _STOPPED, _STUCK = "done", "stopped", "stuck"


class AudioPlayer:
    """Manages audio playback, queue processing state, and pause/resume/stop controls."""

    def __init__(self):
        """Initializes Pygame mixer audio subsystem."""
        self.logger = get_logger()
        self._lock = threading.Lock()
        self._is_paused = False
        self._stop_event = threading.Event()
        self._current_file: Path | None = None
        self._device: str | None = None  # sound output in use; None = the Windows default
        # Called with a short message when playback gets stuck (set by main to show a pop-up).
        self.on_stall: Callable[[str], None] | None = None

        try:
            pygame.mixer.init()
            self.logger.info("Audio player initialized successfully with pygame.mixer.")
        except pygame.error as e:
            self.logger.error(f"Failed to initialize audio mixer: {e}")

    def play_file(self, file_path: Path) -> bool:
        """Plays specified MP3 audio file and blocks until completed or interrupted."""
        with self._lock:
            self._is_paused = False
            self._stop_event.clear()
            self._current_file = file_path

        if not file_path.exists():
            self.logger.error(f"Audio file not found: {file_path}")
            return False

        recover = AUTO_RECOVER_STALLED_PLAYBACK
        outputs_to_try: list[str | None] | None = None
        try:
            clip_seconds = self._clip_seconds(file_path)
            self.logger.info(f"Playing audio: {file_path.name}")
            first_attempt = True
            while True:
                outcome, played = self._play_once(file_path, clip_seconds, give_up_when_stuck=recover)
                if outcome != _STUCK:
                    return outcome == _DONE
                # Only reached when recovery is on: switch the output and play the clip again.
                if first_attempt:
                    self._report_stall(file_path, clip_seconds, played, recover)
                    first_attempt = False
                if outputs_to_try is None:
                    outputs_to_try = self._recovery_order()
                while True:  # open the next output; skip ones that fail to open
                    if self._stop_event.is_set():
                        return False
                    if not outputs_to_try:
                        self.logger.error(f"Playback stuck on every sound output; giving up on {file_path.name}.")
                        self._switch_output(None)  # leave the sound system open for the next clip
                        return False
                    if self._switch_output(outputs_to_try.pop(0)):
                        break
        except (pygame.error, OSError) as e:
            self.logger.error(f"Playback error for file {file_path.name}: {e}")
            return False

    def _play_once(self, file_path: Path, clip_seconds: float, give_up_when_stuck: bool) -> tuple[str, float]:
        """Plays the clip on the current output; returns (done / stopped / stuck, seconds played).

        A clip still busy STALL_GRACE_SECONDS past its length is stuck. Without give_up_when_stuck it
        is reported and playback keeps waiting (for the clip to end, or Stop / Skip).
        """
        if self._stop_event.is_set():  # Stop pressed while the output was being switched
            return _STOPPED, 0.0
        pygame.mixer.music.load(str(file_path))
        pygame.mixer.music.play()
        played = 0.0  # seconds spent playing, pauses not counted
        last_check = time.monotonic()
        stall_reported = False
        while pygame.mixer.music.get_busy() or self._is_paused:
            if self._stop_event.wait(PLAYBACK_CHECK_SECONDS):
                pygame.mixer.music.stop()
                return _STOPPED, played
            now = time.monotonic()
            if not self._is_paused:
                # Capped: monotonic time keeps counting while the PC sleeps, which is not a stall.
                played += min(now - last_check, MAX_CHECK_STEP_SECONDS)
            last_check = now
            if not stall_reported and played > clip_seconds + STALL_GRACE_SECONDS:
                if give_up_when_stuck:
                    pygame.mixer.music.stop()
                    return _STUCK, played
                stall_reported = True
                self._report_stall(file_path, clip_seconds, played, recovering=False)
        return (_STOPPED if self._stop_event.is_set() else _DONE), played

    def _clip_seconds(self, file_path: Path) -> float:
        """Length of the clip in seconds (decoded, ~10 ms); estimated from the file size if that fails."""
        try:
            return pygame.mixer.Sound(str(file_path)).get_length()
        except (pygame.error, OSError) as e:
            self.logger.debug(f"Clip length unreadable, estimating from size: {e}")
            return file_path.stat().st_size / FALLBACK_BYTES_PER_SECOND

    def _report_stall(self, file_path: Path, clip_seconds: float, played: float, recovering: bool) -> None:
        """Logs a stuck clip and tells the user (once per clip)."""
        action = "switching the sound output and replaying it" if recovering else (
            "still waiting; restart the app, or press Stop or Skip")
        self.logger.warning(
            f"Playback stuck: {file_path.name} is {clip_seconds:.1f}s long but has been playing for "
            f"{played:.1f}s on {self._device or 'the default output'}; {action}.")
        if self.on_stall:
            try:
                self.on_stall(RECOVERING_MESSAGE if recovering else STALL_MESSAGE)
            except Exception as e:  # noqa: BLE001 - a failed pop-up must not end playback
                self.logger.error(f"Could not show the stuck-playback notice: {e}")

    def _recovery_order(self) -> list[str | None]:
        """Outputs to try after a stall: the default reopened first, then every other output by name."""
        try:
            from pygame._sdl2 import audio as sdl_audio  # only needed on recovery
            names = list(sdl_audio.get_audio_device_names(False))
        except (ImportError, pygame.error) as e:
            self.logger.error(f"Could not list sound outputs: {e}")
            names = []
        return [None, *(name for name in names if name != self._device)]

    def _switch_output(self, device: str | None) -> bool:
        """Restarts the sound system on the given output (None = Windows default); True if it opened."""
        with self._lock:
            try:
                pygame.mixer.music.stop()
                pygame.mixer.quit()
                if device:
                    pygame.mixer.init(devicename=device)
                else:
                    pygame.mixer.init()
                self._device = device
                self.logger.warning(f"Sound output switched to {device or 'the default output'}.")
                return True
            except pygame.error as e:
                self.logger.error(f"Could not open sound output {device or 'default'}: {e}")
                return False

    def pause(self) -> None:
        """Pauses currently playing audio stream."""
        with self._lock:
            try:
                if pygame.mixer.music.get_busy() and not self._is_paused:
                    pygame.mixer.music.pause()
                    self._is_paused = True
                    self.logger.info("Audio playback paused.")
            except pygame.error as e:
                self.logger.error(f"Could not pause: {e}")

    def resume(self) -> None:
        """Resumes paused audio stream."""
        with self._lock:
            if self._is_paused:
                try:
                    pygame.mixer.music.unpause()
                except pygame.error as e:
                    self.logger.error(f"Could not resume: {e}")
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
