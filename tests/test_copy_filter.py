"""Decisions about which clipboard changes are read aloud (pure logic, fake clock)."""

import unittest
from types import MappingProxyType

from services.clipboard_monitor import RECENT_TEXT_SECONDS, CopyFilter, is_same_app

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

    def background(self, text, after=10.0):
        self.now += after
        return self.filter.decide(text, background_write=True)

    def test_late_background_restore_is_ignored(self):
        self.copy(A)
        self.copy(B, after=3)
        accept, reason = self.background(A, after=30)  # logs: 15-60 s after B
        self.assertFalse(accept)
        self.assertIn("background", reason)

    def test_background_restore_after_several_changes_is_ignored(self):
        self.copy(A)
        self.copy("yes please", after=2)
        self.copy(B, after=30)
        self.copy(C, after=2)
        self.assertFalse(self.background(A, after=1.5)[0])

    def test_background_rewrite_of_the_same_text_is_ignored(self):
        self.copy(A)
        self.assertFalse(self.background(A, after=10)[0])

    def test_background_new_text_is_read(self):
        self.copy(A)
        self.assertEqual(self.background(B, after=20), (True, "new"))  # e.g. Wispr Flow dictation

    def test_users_own_late_recopy_is_read(self):
        self.copy(A)
        self.copy(B, after=3)
        self.assertEqual(self.copy(A, after=30), (True, "new"))

    def test_background_write_of_old_text_is_read_after_the_recent_window(self):
        self.copy(A)
        self.copy(B, after=3)
        self.assertTrue(self.background(A, after=RECENT_TEXT_SECONDS + 1)[0])


class SameAppTest(unittest.TestCase):
    """WebView2 apps (Teams, new Outlook, WhatsApp) copy from a child process of the app in front."""

    # 300 = ms-teams.exe (in front), 310/320 = its msedgewebview2.exe children, 900 = Wispr Flow
    PARENTS = MappingProxyType({300: 4, 310: 300, 320: 310, 900: 4})

    def test_child_and_grandchild_of_the_app_in_front_count_as_that_app(self):
        self.assertTrue(is_same_app(310, 300, self.PARENTS))
        self.assertTrue(is_same_app(320, 300, self.PARENTS))
        self.assertTrue(is_same_app(300, 300, self.PARENTS))

    def test_other_programs_and_no_owner_do_not(self):
        self.assertFalse(is_same_app(900, 300, self.PARENTS))
        self.assertFalse(is_same_app(0, 300, self.PARENTS))
        self.assertFalse(is_same_app(300, 310, self.PARENTS))  # a parent is not under its child

    def test_parent_loop_ends(self):
        self.assertFalse(is_same_app(1, 2, {1: 3, 3: 1}))


if __name__ == "__main__":
    unittest.main()
