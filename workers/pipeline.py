"""Pipeline manager orchestrating text processing, queue streaming, workers, and playback controls."""

import queue
import time
from collections.abc import Callable
from typing import Any

from services.audio_player import AudioPlayer
from services.audio_store import AudioStore
from services.chunker import TextChunker
from services.openai_tts import OpenAITTSService
from services.speech_filters import describe_path_copy
from services.text_cleaner import TextCleaner
from utils.config_loader import Config
from utils.hashing import compute_text_hash
from utils.logger import get_logger
from workers.playback_worker import PlaybackWorker
from workers.tts_worker import TextTask, TTSWorker


class PipelineManager:
    """Orchestrates producer-consumer streaming pipeline and manages application playback controls."""

    def __init__(self, config: Config, tts_service: OpenAITTSService):
        """Initializes pipeline services, worker queues, and playback controllers."""
        self.config = config
        self.tts_service = tts_service
        self.logger = get_logger()

        self.cleaner = TextCleaner()
        self.chunker = TextChunker(chunk_size=config.chunk_size)
        self.audio_store = AudioStore(store_dir=config.audio_store_dir, enabled=config.enable_cache)
        self.audio_player = AudioPlayer()

        self.text_queue: queue.Queue = queue.Queue()
        self.audio_queue: queue.Queue = queue.Queue()

        self.tts_worker = TTSWorker(
            text_queue=self.text_queue,
            audio_queue=self.audio_queue,
            tts_service=self.tts_service,
            audio_store=self.audio_store
        )

        self.playback_worker = PlaybackWorker(
            audio_queue=self.audio_queue,
            audio_player=self.audio_player
        )

        self._last_raw_text: str | None = None
        self._last_cleaned_text: str | None = None
        self._current_doc_id: str | None = None

    def start(self) -> None:
        """Starts worker threads for TTS generation and audio streaming."""
        self.tts_worker.start()
        self.playback_worker.start()
        self.logger.info("Pipeline manager started.")

    def stop(self) -> None:
        """Stops worker threads and halts playback."""
        self.stop_everything()
        self.tts_worker.stop()
        self.playback_worker.stop()
        self.logger.info("Pipeline manager stopped.")

    def process_new_clipboard_text(self, raw_text: str) -> None:
        """Cleans, chunks, and queues new copied text for streaming TTS generation and playback."""
        path_speech = describe_path_copy(raw_text)
        if path_speech:
            # A copied Windows path: say only the last folder, or "folder, file". Short on purpose.
            self.logger.info("Copied text is a Windows path; reading only its last part.")
            cleaned_text = path_speech
        else:
            cleaned_text = self.cleaner.clean(raw_text)
        if not cleaned_text or (not path_speech and len(cleaned_text) < self.config.min_text_length):
            self.logger.info("Cleaned text is too short or empty; skipping synthesis.")
            return

        doc_id = f"doc_{int(time.time())}_{compute_text_hash(cleaned_text)[:8]}"
        chunks = self.chunker.chunk_text(cleaned_text)
        
        self._last_raw_text = raw_text
        self._last_cleaned_text = cleaned_text
        self._current_doc_id = doc_id

        self.logger.info(f"Queuing document {doc_id} ({len(cleaned_text)} chars, {len(chunks)} chunks)...")

        for idx, chunk in enumerate(chunks):
            task = TextTask(
                doc_id=doc_id,
                chunk_index=idx,
                total_chunks=len(chunks),
                text=chunk
            )
            self.text_queue.put(task)

    def pause_audio(self) -> None:
        """Pauses current audio playback."""
        self.audio_player.pause()

    def resume_audio(self) -> None:
        """Resumes current audio playback."""
        self.audio_player.resume()

    def toggle_pause_audio(self) -> None:
        """Toggles audio playback pause/resume state."""
        self.audio_player.toggle_pause()

    def skip_current_document(self) -> None:
        """Skips the document being played; documents queued after it still play, in copy order."""
        doc_id = self.playback_worker.skip_current_document()
        if doc_id is None:
            self.logger.info("Skip pressed, but nothing is playing.")
            return
        dropped = _drop_document(self.text_queue, doc_id) + _drop_document(self.audio_queue, doc_id)
        self.logger.info(f"Skipped document {doc_id} ({dropped} later chunks dropped); the rest of the queue continues.")

    def stop_everything(self) -> None:
        """Clears all pending tasks and stops audio playback immediately."""
        self.logger.info("Stopping all audio generation and playback...")
        # Empty the queues before stopping the player: once stopped, the playback worker takes the
        # next waiting clip straight away, so clearing afterwards let one more clip play.
        _drop_tasks(self.text_queue, lambda _task: True)
        _drop_tasks(self.audio_queue, lambda _task: True)
        self.audio_player.stop()

    def replay_current_document(self) -> None:
        """Replays the most recently processed text document."""
        if self._last_raw_text:
            self.logger.info("Replaying current document...")
            self.stop_everything()
            self.process_new_clipboard_text(self._last_raw_text)
        else:
            self.logger.info("No active document available to replay.")


def _drop_document(work_queue: queue.Queue, doc_id: str) -> int:
    """Removes one document's waiting tasks from a queue, keeping the order of the rest; returns how many."""
    return _drop_tasks(work_queue, lambda task: task.doc_id == doc_id)


def _drop_tasks(work_queue: queue.Queue, should_drop: Callable[[Any], bool]) -> int:
    """Removes waiting tasks that match, keeping order and worker stop markers; returns how many."""
    with work_queue.mutex:
        kept = [t for t in work_queue.queue if t is None or not should_drop(t)]  # None is a worker stop marker
        dropped = len(work_queue.queue) - len(kept)
        work_queue.queue.clear()
        work_queue.queue.extend(kept)
        if dropped:
            work_queue.unfinished_tasks -= dropped
            if work_queue.unfinished_tasks <= 0:
                work_queue.unfinished_tasks = 0
                work_queue.all_tasks_done.notify_all()
    return dropped
