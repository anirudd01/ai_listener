"""TTS Worker thread generating or retrieving cached audio chunks into the playback queue."""

import queue
import threading
from dataclasses import dataclass
from pathlib import Path

from services.audio_store import AudioStore
from services.openai_tts import OpenAITTSService
from utils.hashing import compute_cache_key
from utils.logger import get_logger


@dataclass
class TextTask:
    """Represents a text chunk task waiting for speech synthesis."""
    doc_id: str
    chunk_index: int
    total_chunks: int
    text: str

@dataclass
class AudioTask:
    """Represents a synthesized audio file ready for playback."""
    doc_id: str
    chunk_index: int
    total_chunks: int
    audio_path: Path
    text: str

class TTSWorker:
    """Producer worker converting text chunks to speech using cache or OpenAI API."""

    def __init__(
        self,
        text_queue: queue.Queue,
        audio_queue: queue.Queue,
        tts_service: OpenAITTSService,
        audio_store: AudioStore
    ):
        """Initializes queues, TTS service, and the central audio store."""
        self.text_queue = text_queue
        self.audio_queue = audio_queue
        self.tts_service = tts_service
        self.audio_store = audio_store
        self.logger = get_logger()

        self._running = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Starts worker thread for TTS generation."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="TTSWorkerThread")
        self._thread.start()
        self.logger.info("TTS Generation Worker started.")

    def stop(self) -> None:
        """Stops TTS worker thread."""
        self._running = False
        self.text_queue.put(None)  # wake the worker so it exits now
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.logger.info("TTS Generation Worker stopped.")

    def _run(self) -> None:
        """Main processing loop fetching text tasks and outputting audio tasks."""
        while self._running:
            task: TextTask | None = self.text_queue.get()  # blocks until work or the stop marker arrives
            if task is None:
                self.text_queue.task_done()
                break

            try:
                cache_key = compute_cache_key(
                    task.text,
                    self.tts_service.model,
                    self.tts_service.voice,
                    self.tts_service.speed
                )

                info = {
                    "text": task.text,
                    "model": self.tts_service.model,
                    "voice": self.tts_service.voice,
                    "speed": self.tts_service.speed,
                }
                audio_path = self.audio_store.find(cache_key, info)
                if audio_path is None:
                    partial_path = self.audio_store.new_partial_path(cache_key)
                    generated_path = self.tts_service.generate_speech(task.text, partial_path)
                    audio_path = self.audio_store.commit(cache_key, generated_path, info)

                audio_task = AudioTask(
                    doc_id=task.doc_id,
                    chunk_index=task.chunk_index,
                    total_chunks=task.total_chunks,
                    audio_path=audio_path,
                    text=task.text
                )
                self.audio_queue.put(audio_task)
            except Exception as e:  # noqa: BLE001 - one bad chunk must not stop the worker thread
                self.logger.error(f"Error in TTS worker processing chunk {task.chunk_index}: {e}")
            finally:
                self.text_queue.task_done()
