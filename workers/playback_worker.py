"""Playback Worker thread consuming synthesized audio files and sending them to audio player."""

import queue
import threading
from collections.abc import Callable

from services.audio_player import AudioPlayer
from utils.logger import get_logger
from workers.tts_worker import AudioTask


class PlaybackWorker:
    """Consumer worker processing audio playback queue sequentially."""

    def __init__(
        self,
        audio_queue: queue.Queue,
        audio_player: AudioPlayer,
        on_playback_complete: Callable[[str], None] | None = None
    ):
        """Initializes playback queue, audio player service, and completion callback."""
        self.audio_queue = audio_queue
        self.audio_player = audio_player
        self.on_playback_complete = on_playback_complete
        self.logger = get_logger()

        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._current_doc_id: str | None = None
        self._current_doc_done = True  # the current document's last chunk has been reached
        self._skipped_doc_id: str | None = None

    def start(self) -> None:
        """Starts background thread for audio playback."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="PlaybackWorkerThread")
        self._thread.start()
        self.logger.info("Audio Playback Worker started.")

    def stop(self) -> None:
        """Stops background playback worker thread."""
        self._running = False
        self.audio_queue.put(None)  # wake the worker so it exits now
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.logger.info("Audio Playback Worker stopped.")

    def skip_current_document(self) -> str | None:
        """Stops the document being played and drops its later chunks; returns its id, or None if none is playing."""
        with self._lock:
            doc_id = None if self._current_doc_done else self._current_doc_id
            self._skipped_doc_id = doc_id
        if doc_id is not None:
            self.audio_player.stop()
        return doc_id

    def _run(self) -> None:
        """Main loop consuming audio tasks and executing playback."""
        while self._running:
            task: AudioTask | None = self.audio_queue.get()  # blocks until work or the stop marker arrives
            if task is None:
                self.audio_queue.task_done()
                break

            last_chunk = task.chunk_index + 1 == task.total_chunks
            with self._lock:
                if task.doc_id == self._skipped_doc_id:
                    # A chunk of the skipped document that was still being synthesized when Skip was pressed.
                    skipped = True
                else:
                    skipped = False
                    if task.doc_id != self._current_doc_id:
                        self._current_doc_id = task.doc_id
                        self._skipped_doc_id = None
                    self._current_doc_done = False
            if skipped:
                self.audio_queue.task_done()
                continue

            self.logger.info(f"Playing chunk {task.chunk_index + 1}/{task.total_chunks} for doc {task.doc_id}...")
            success = self.audio_player.play_file(task.audio_path)
            if last_chunk:
                with self._lock:
                    if self._current_doc_id == task.doc_id:
                        self._current_doc_done = True

            if success and last_chunk:
                self.logger.info(f"Finished playback for document {task.doc_id}.")
                if self.on_playback_complete:
                    self.on_playback_complete(task.doc_id)

            self.audio_queue.task_done()
