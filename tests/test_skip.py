"""Skip drops only the document being played; documents queued after it still play, in copy order."""

import queue
import threading
import unittest
from pathlib import Path

from utils.logger import get_logger
from workers.pipeline import PipelineManager
from workers.playback_worker import PlaybackWorker
from workers.tts_worker import AudioTask, TextTask

WAIT = 5.0


class FakePlayer:
    """Plays a file by waiting until the test finishes it or Skip stops it; records what was played."""

    def __init__(self):
        self.played: list[str] = []
        self.started = threading.Event()
        self._finish = threading.Event()
        self._stopped = threading.Event()

    def play_file(self, path: Path) -> bool:
        self._finish.clear()
        self._stopped.clear()
        self.played.append(path.name)
        self.started.set()
        while not (self._finish.is_set() or self._stopped.is_set()):
            self._finish.wait(0.01)
        return not self._stopped.is_set()

    def finish(self):
        self.started.clear()
        self._finish.set()

    def stop(self):
        self.started.clear()
        self._stopped.set()


def audio(doc_id: str, index: int, total: int) -> AudioTask:
    return AudioTask(doc_id, index, total, Path(f"{doc_id}-{index}.mp3"), "text")


class SkipTest(unittest.TestCase):
    def setUp(self):
        self.player = FakePlayer()
        self.audio_queue: queue.Queue = queue.Queue()
        self.text_queue: queue.Queue = queue.Queue()
        self.worker = PlaybackWorker(self.audio_queue, self.player)
        self.pipeline = PipelineManager.__new__(PipelineManager)  # only the parts Skip uses
        self.pipeline.logger = get_logger()
        self.pipeline.text_queue = self.text_queue
        self.pipeline.audio_queue = self.audio_queue
        self.pipeline.playback_worker = self.worker
        self.worker.start()

    def tearDown(self):
        self.player.finish()
        self.worker.stop()

    def wait_playing(self, name: str):
        self.assertTrue(self.player.started.wait(WAIT), f"nothing started; played {self.player.played}")
        self.assertEqual(self.player.played[-1], name)

    def test_skip_keeps_the_documents_queued_after_it(self):
        self.audio_queue.put(audio("A", 0, 2))
        self.wait_playing("A-0.mp3")
        self.audio_queue.put(audio("A", 1, 2))
        self.audio_queue.put(audio("B", 0, 1))
        self.audio_queue.put(audio("C", 0, 1))
        self.text_queue.put(TextTask("A", 2, 3, "rest of A"))
        self.text_queue.put(TextTask("D", 0, 1, "D"))

        self.pipeline.skip_current_document()

        self.wait_playing("B-0.mp3")
        self.player.finish()
        self.wait_playing("C-0.mp3")
        self.assertEqual(self.player.played, ["A-0.mp3", "B-0.mp3", "C-0.mp3"])
        self.assertEqual([t.doc_id for t in self.text_queue.queue], ["D"])

    def test_chunk_of_the_skipped_document_that_arrives_late_is_not_played(self):
        self.audio_queue.put(audio("A", 0, 2))
        self.wait_playing("A-0.mp3")
        self.pipeline.skip_current_document()
        self.audio_queue.put(audio("A", 1, 2))  # was still being synthesized when Skip was pressed
        self.audio_queue.put(audio("B", 0, 1))
        self.wait_playing("B-0.mp3")
        self.assertEqual(self.player.played, ["A-0.mp3", "B-0.mp3"])

    def test_skip_with_nothing_playing_keeps_the_queue(self):
        self.audio_queue.put(audio("A", 0, 1))
        self.wait_playing("A-0.mp3")
        self.player.finish()
        self.audio_queue.join()  # A has finished; nothing is playing now
        self.text_queue.put(TextTask("B", 0, 1, "B"))

        self.pipeline.skip_current_document()

        self.assertEqual([t.doc_id for t in self.text_queue.queue], ["B"])
        self.audio_queue.put(audio("B", 0, 1))
        self.wait_playing("B-0.mp3")

    def test_stop_clears_the_queue_before_the_next_clip_can_start(self):
        self.pipeline.audio_player = self.player
        self.audio_queue.put(audio("A", 0, 1))
        self.wait_playing("A-0.mp3")
        self.audio_queue.put(audio("B", 0, 1))
        self.text_queue.put(TextTask("C", 0, 1, "C"))

        self.pipeline.stop_everything()

        self.assertFalse(self.player.started.wait(0.3), f"played after Stop: {self.player.played}")
        self.assertEqual(self.player.played, ["A-0.mp3"])
        self.assertEqual(self.text_queue.unfinished_tasks, 0)  # cleared tasks are counted as done
        self.assertEqual(self.audio_queue.unfinished_tasks, 0)


if __name__ == "__main__":
    unittest.main()
