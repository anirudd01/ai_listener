"""Central audio store and TTS worker: reuse, ordering, metadata, prompt shutdown."""

import json
import queue
import tempfile
import time
import unittest
from pathlib import Path

from services.audio_store import AudioStore
from workers.tts_worker import TextTask, TTSWorker


class FakeTTS:
    model, voice, speed = "m", "v", 1.4

    def __init__(self):
        self.calls = 0

    def generate_speech(self, text, out):
        self.calls += 1
        out.write_bytes(text.encode() * 10)
        return out


class AudioStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store_dir = Path(self.tmp.name) / "audio_store"
        self.store_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_documents(self, store, tts, documents):
        text_q, audio_q = queue.Queue(), queue.Queue()
        worker = TTSWorker(text_q, audio_q, tts, store)
        worker.start()
        for doc_id, chunks in documents:
            for i, chunk in enumerate(chunks):
                text_q.put(TextTask(doc_id, i, len(chunks), chunk))
        text_q.join()
        worker.stop()
        return [audio_q.get_nowait() for _ in range(audio_q.qsize())]

    def test_leftover_partial_files_removed_at_startup(self):
        (self.store_dir / "abc.1234.part").write_bytes(b"x")
        AudioStore(self.store_dir)
        self.assertEqual(list(self.store_dir.glob("*.part")), [])

    def test_repeat_document_reuses_audio_in_order(self):
        tts = FakeTTS()
        out = self.run_documents(AudioStore(self.store_dir), tts, [
            ("doc_A", ["alpha", "beta"]), ("doc_B", ["gamma"]), ("doc_A2", ["alpha", "beta"]),
        ])
        self.assertEqual(
            [(t.doc_id, t.chunk_index) for t in out],
            [("doc_A", 0), ("doc_A", 1), ("doc_B", 0), ("doc_A2", 0), ("doc_A2", 1)],
        )
        self.assertEqual(tts.calls, 3)
        self.assertEqual(out[0].audio_path, out[3].audio_path)
        suffixes = sorted(p.suffix for p in self.store_dir.iterdir())
        self.assertEqual(suffixes, [".json"] * 3 + [".mp3"] * 3)
        meta = json.loads(out[0].audio_path.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((meta["text"], meta["model"], meta["use_count"]), ("alpha", "m", 2))

    def test_worker_stops_promptly_when_idle(self):
        worker = TTSWorker(queue.Queue(), queue.Queue(), FakeTTS(), AudioStore(self.store_dir))
        worker.start()
        started = time.perf_counter()
        worker.stop()
        self.assertLess(time.perf_counter() - started, 0.2)
        self.assertFalse(worker._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
