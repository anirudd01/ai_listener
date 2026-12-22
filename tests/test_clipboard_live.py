"""Event-driven monitor against the real Windows clipboard; the clipboard is restored afterwards.

Test writes carry the ignore marker, so an AI Listener running on this PC stays silent during the tests.
"""

import queue
import sys
import time
import unittest

import pyperclip

from tests.clipboard_helpers import copy_marked

A = "Live clipboard test, first text, long enough to pass the length filter easily."
B = "Live clipboard test, dictated text, long enough to pass the length filter too."


@unittest.skipUnless(sys.platform == "win32", "Windows clipboard listener")
class ClipboardMonitorLiveTest(unittest.TestCase):
    def setUp(self):
        from services.clipboard_monitor import ClipboardMonitor

        try:
            self.saved = pyperclip.paste()
        except pyperclip.PyperclipException:
            self.skipTest("clipboard unavailable (PC locked or asleep)")
        copy_marked("x")  # neutral start state, ignored as too short
        self.copies = queue.Queue()
        self.session_ended = queue.Queue()
        self.monitor = ClipboardMonitor(
            self.copies.put, min_length=50, on_session_end=lambda: self.session_ended.put(True),
            honor_ignore_marker=False,
        )
        self.now = 1000.0
        self.monitor.filter.clock = lambda: self.now
        self.monitor.start()

    def tearDown(self):
        self.monitor.stop()
        copy_marked(self.saved)

    def next_copy(self):
        return self.copies.get(timeout=3.0)

    def assert_nothing_read(self):
        with self.assertRaises(queue.Empty):
            self.copies.get(timeout=0.7)

    def test_copy_and_recopy(self):
        # Test writes come from a window that is gone at once (a background write); act as the user's own copy.
        self.monitor._clipboard_writer = lambda: (False, "test copy, as the app in front")
        copy_marked(A)
        self.assertEqual(self.next_copy(), A)
        self.now += 10
        copy_marked(A)
        self.assertEqual(self.next_copy(), A)

    def test_wispr_style_restore_reads_only_the_dictation(self):
        copy_marked(A)
        self.assertEqual(self.next_copy(), A)
        self.now += 30
        copy_marked(B)
        self.assertEqual(self.next_copy(), B)
        self.now += 1
        copy_marked(A)  # put back, as Wispr Flow does after pasting
        self.assert_nothing_read()

    def test_late_background_write_of_earlier_text_is_not_read_again(self):
        copy_marked(A)
        self.assertEqual(self.next_copy(), A)
        self.now += 30
        copy_marked(B)
        self.assertEqual(self.next_copy(), B)
        self.now += 30  # well past the quick-restore window
        copy_marked(A)  # written back by a program that is not in front
        self.assert_nothing_read()

    def test_running_app_ignores_marked_test_writes(self):
        from services.clipboard_monitor import ClipboardMonitor

        app_copies = queue.Queue()
        app_monitor = ClipboardMonitor(app_copies.put, min_length=50)  # like the real app
        app_monitor.start()
        try:
            copy_marked(A)
            self.assertEqual(self.next_copy(), A)  # the test monitor sees it...
            with self.assertRaises(queue.Empty):  # ...the app-style monitor does not
                app_copies.get(timeout=0.7)
        finally:
            app_monitor.stop()

    def test_paused_ignores_then_resume_reads_latest(self):
        self.monitor.pause_monitoring()
        copy_marked(A)
        self.assert_nothing_read()
        self.monitor.resume_monitoring()
        self.assertEqual(self.next_copy(), A)


@unittest.skipUnless(sys.platform == "win32", "Windows clipboard listener")
class ClipboardMonitorWindowTest(unittest.TestCase):
    """Listener window behaviour that does not need clipboard access (runs even while locked)."""

    def setUp(self):
        from services.clipboard_monitor import ClipboardMonitor

        self.session_ended = queue.Queue()
        self.monitor = ClipboardMonitor(
            lambda text: None, min_length=50, on_session_end=lambda: self.session_ended.put(True)
        )
        self.monitor.start()

    def tearDown(self):
        self.monitor.stop()

    def test_session_end_message_calls_back(self):
        from services.clipboard_monitor import WM_ENDSESSION

        self.monitor._user32.PostMessageW(self.monitor._hwnd, WM_ENDSESSION, 1, 0)
        self.assertTrue(self.session_ended.get(timeout=3))

    def test_stop_is_prompt(self):
        started = time.perf_counter()
        self.monitor.stop()
        self.assertLess(time.perf_counter() - started, 1.0)  # a locked-PC read can hold the thread ~0.5 s
        self.assertFalse(self.monitor._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
