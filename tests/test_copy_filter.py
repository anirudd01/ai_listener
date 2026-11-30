"""Decisions about which clipboard changes are read aloud (pure logic, fake clock)."""

import unittest

from services.clipboard_monitor import CopyFilter

A = "First paragraph that is comfortably longer than the fifty character minimum."
B = "Dictated text from a voice typing tool, also longer than fifty characters."
C = "A third, unrelated text that is long enough to be read out loud as well."


class CopyFilterTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.filter = CopyFilter(min_length=50, clock=lambda: self.now)

    def copy(self, text, after=10.0):
        self.now += after
        return self.filter.decide(text)

    def test_new_copy_is_read(self):
        self.assertEqual(self.copy(A), (True, "new"))

    def test_short_and_empty_are_ignored(self):
        self.assertFalse(self.copy("too short")[0])
        self.assertFalse(self.copy("")[0])
        self.assertFalse(self.copy(None)[0])

    def test_recopy_replays_after_debounce(self):
        self.copy(A)
        self.assertEqual(self.copy(A, after=5), (True, "replay"))

    def test_double_ctrl_c_reads_once(self):
        self.copy(A)
        self.assertFalse(self.copy(A, after=0.5)[0])

    def test_wispr_restore_is_ignored_but_dictation_is_read(self):
        self.copy(A)
        self.assertEqual(self.copy(B, after=20), (True, "new"))  # dictation put on the clipboard
        accept, reason = self.copy(A, after=1.0)  # previous clipboard put back
        self.assertFalse(accept)
        self.assertIn("restored", reason)

    def test_restore_rule_needs_the_text_from_before(self):
        self.copy(A)
        self.copy(B, after=20)
        self.assertEqual(self.copy(C, after=1), (True, "new"))

    def test_going_back_to_older_text_later_replays(self):
        self.copy(A)
        self.copy(B, after=20)
        self.assertTrue(self.copy(A, after=30)[0])

    def test_restore_after_short_dictation_is_ignored(self):
        self.copy(A)
        self.copy("yes please", after=20)
        self.assertFalse(self.copy(A, after=1)[0])


if __name__ == "__main__":
    unittest.main()
