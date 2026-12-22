"""A clip that never ends (the sound library stopped moving) is logged once and shown to the user."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import services.audio_player as audio_player_module
from services.audio_player import RECOVERING_MESSAGE, STALL_MESSAGE, AudioPlayer

CLIP_SECONDS = 0.2
GRACE_SECONDS = 0.2
_real_clock = time.monotonic  # the fake player keeps real time when a test fakes a sleep


class FakeMusic:
    """Stands in for pygame.mixer.music: busy until stopped, or until `ends_after` seconds have passed."""

    def __init__(self, ends_after: float | None = None):
        self.ends_after = ends_after
        self.stuck_plays: int | None = None  # if set, only the first N plays are stuck
        self.started_at = 0.0
        self.stopped = False
        self.plays = 0

    def load(self, _path):
        pass

    def play(self):
        self.plays += 1
        self.started_at = _real_clock()
        self.stopped = False

    def get_busy(self):
        if self.stopped:
            return False
        if self.stuck_plays is not None and self.plays <= self.stuck_plays:
            return True
        return self.ends_after is None or _real_clock() - self.started_at < self.ends_after

    def stop(self):
        self.stopped = True

    def pause(self):
        pass

    def unpause(self):
        pass


class StuckPlaybackTest(unittest.TestCase):
    def setUp(self):
        self.music = FakeMusic()
        patches = [
            mock.patch.object(audio_player_module.pygame.mixer, "init"),
            mock.patch.object(audio_player_module.pygame.mixer, "music", self.music),
            mock.patch.object(audio_player_module, "STALL_GRACE_SECONDS", GRACE_SECONDS),
            mock.patch.object(AudioPlayer, "_clip_seconds", return_value=CLIP_SECONDS),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.clip = Path(folder.name) / "clip.mp3"
        self.clip.write_bytes(b"x")
        self.player = AudioPlayer()
        self.notices: list[str] = []
        self.player.on_stall = self.notices.append

    def play_in_background(self) -> dict:
        result: dict = {}
        thread = threading.Thread(target=lambda: result.setdefault("ok", self.player.play_file(self.clip)))
        thread.start()
        self.addCleanup(thread.join, 5)
        result["thread"] = thread
        return result

    def test_stuck_clip_is_reported_once_and_waits_for_stop(self):
        with self.assertLogs("AIListener", "WARNING") as logs:
            result = self.play_in_background()
            time.sleep(CLIP_SECONDS + GRACE_SECONDS + 0.6)
            self.assertTrue(result["thread"].is_alive(), "a stuck clip should keep waiting (no auto restart)")
            self.player.stop()
            result["thread"].join(5)
        self.assertEqual(self.notices, [STALL_MESSAGE])
        self.assertEqual(len([r for r in logs.output if "Playback stuck" in r]), 1)
        self.assertFalse(result["ok"])
        self.assertEqual(self.music.plays, 1)

    def test_clip_that_ends_in_time_is_not_reported(self):
        self.music.ends_after = CLIP_SECONDS
        self.assertTrue(self.player.play_file(self.clip))
        self.assertEqual(self.notices, [])

    def test_paused_time_does_not_count(self):
        result = self.play_in_background()
        time.sleep(0.05)
        with self.player._lock:
            self.player._is_paused = True  # what pause() sets; pygame is faked here
        time.sleep(CLIP_SECONDS + GRACE_SECONDS + 0.4)
        self.player.stop()
        result["thread"].join(5)
        self.assertEqual(self.notices, [])

    def test_sleep_during_a_clip_is_not_a_stall(self):
        self.music.ends_after = CLIP_SECONDS + 0.1
        real_monotonic = time.monotonic
        jumped = []

        def monotonic_with_sleep():
            # The PC sleeps for a minute right after the clip starts; monotonic time keeps counting.
            if not jumped and real_monotonic() - self.music.started_at > 0.05:
                jumped.append(True)
            return real_monotonic() + (60.0 if jumped else 0.0)

        # Real-sized grace: one capped step (MAX_CHECK_STEP_SECONDS) must fit inside it.
        with mock.patch.object(audio_player_module, "STALL_GRACE_SECONDS", 2.0), \
                mock.patch.object(audio_player_module.time, "monotonic", monotonic_with_sleep):
            self.assertTrue(self.player.play_file(self.clip))
        self.assertTrue(jumped)
        self.assertEqual(self.notices, [])

    def recovering(self, outputs, switch_result=True):
        """Turns recovery on with these outputs to try; records every switch in self.switched."""
        self.switched: list = []

        def switch(device):
            self.switched.append(device)
            return switch_result(device) if callable(switch_result) else switch_result

        patches = [
            mock.patch.object(audio_player_module, "AUTO_RECOVER_STALLED_PLAYBACK", True),
            mock.patch.object(AudioPlayer, "_recovery_order", return_value=list(outputs)),
            mock.patch.object(self.player, "_switch_output", side_effect=switch),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_recovery_reopens_the_default_then_moves_to_the_next_output(self):
        self.music.stuck_plays = 2  # stuck on the first output and on the default reopened
        self.music.ends_after = CLIP_SECONDS
        self.recovering([None, "Speakers (Senary Audio)", "LS32H80xU"])
        with self.assertLogs("AIListener", "WARNING") as logs:
            self.assertTrue(self.player.play_file(self.clip))
        self.assertEqual(self.switched, [None, "Speakers (Senary Audio)"])
        self.assertEqual(self.music.plays, 3)
        self.assertEqual(self.notices, [RECOVERING_MESSAGE])
        self.assertEqual(len([r for r in logs.output if "Playback stuck" in r]), 1)

    def test_recovery_gives_up_when_every_output_is_stuck(self):
        self.recovering([None, "Speakers (Senary Audio)"])
        with self.assertLogs("AIListener", "ERROR") as logs:
            self.assertFalse(self.player.play_file(self.clip))
        self.assertEqual(self.switched, [None, "Speakers (Senary Audio)", None])  # default reopened at the end
        self.assertEqual(self.music.plays, 3)
        self.assertTrue(any("every sound output" in r for r in logs.output))

    def test_recovery_skips_an_output_that_will_not_open(self):
        self.music.stuck_plays = 1
        self.music.ends_after = CLIP_SECONDS
        self.recovering([None, "Speakers (Senary Audio)"], switch_result=lambda device: device is not None)
        self.assertTrue(self.player.play_file(self.clip))
        self.assertEqual(self.switched, [None, "Speakers (Senary Audio)"])
        self.assertEqual(self.music.plays, 2)

    def test_stop_during_recovery_is_kept(self):
        self.recovering([None, "Speakers (Senary Audio)"],
                        switch_result=lambda _device: self.player.stop() or True)
        self.assertFalse(self.player.play_file(self.clip))
        self.assertEqual(self.switched, [None])
        self.assertEqual(self.music.plays, 1)  # nothing replayed after Stop

    def test_auto_recover_is_off(self):
        self.assertFalse(audio_player_module.AUTO_RECOVER_STALLED_PLAYBACK)


if __name__ == "__main__":
    unittest.main()
