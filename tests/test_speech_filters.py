"""Windows paths are shortened; keys, hashes and JWTs are left out of the spoken text."""

import unittest

from services.clipboard_monitor import CopyFilter
from services.speech_filters import describe_path_copy, remove_secrets, speak_path
from services.text_cleaner import TextCleaner


class PathTest(unittest.TestCase):
    def test_file_path_says_folder_and_file(self):
        self.assertEqual(describe_path_copy(r"C:\Users\me\Downloads\pyvoicer\main.py"), "pyvoicer, main.py.")

    def test_copy_as_path_with_quotes_and_spaces(self):
        self.assertEqual(describe_path_copy(r'"C:\Program Files\My App\app config.json"'), "My App, app config.json.")

    def test_folder_path_says_last_folder(self):
        self.assertEqual(describe_path_copy("C:\\Users\\aniruddha.murthy\\Downloads\\"), "Downloads.")
        self.assertEqual(describe_path_copy(r"C:\Users\aniruddha.murthy"), "aniruddha.murthy.")
        self.assertEqual(describe_path_copy(r"\\fileserver\share\Team Docs"), "Team Docs.")

    def test_several_paths_one_per_line(self):
        text = "C:\\a\\b\\one.txt\r\nC:\\a\\c\\two.txt"
        self.assertEqual(describe_path_copy(text), "b, one.txt. c, two.txt.")

    def test_prose_is_not_a_path_copy(self):
        self.assertIsNone(describe_path_copy(r"Open C:\temp\x.txt and read it."))

    def test_path_inside_prose_is_shortened(self):
        cleaned = TextCleaner().clean(r"The log is at C:\Users\me\pyvoicer\logs\app.log. Check it daily please.")
        self.assertIn("logs, app.log", cleaned)
        self.assertNotIn("Users", cleaned)

    def test_short_path_is_not_dropped_by_length_filter(self):
        accepted, _ = CopyFilter(min_length=50).decide(r"C:\Users\me\Downloads")
        self.assertTrue(accepted)


class SecretTest(unittest.TestCase):
    def assertRemoved(self, secret):
        text, count = remove_secrets(f"Before {secret} after.")
        self.assertEqual(text, "Before after.", secret)
        self.assertGreaterEqual(count, 1)

    def test_api_keys(self):
        self.assertRemoved("sk-proj-Abc123Def456Ghi789Jkl012Mno345")
        self.assertRemoved("ghp_1234567890abcdefABCDEF1234567890abcd")
        self.assertRemoved("AKIAIOSFODNN7EXAMPLE")

    def test_hashes(self):
        self.assertRemoved("ae07602")
        self.assertRemoved("e2ff793b7e8184c782578e786e8f8ef973f184e2ac0c5d48034faede650f5c88")
        self.assertRemoved("3f2504e0-4f89-11d3-9a0c-0305e82c3301")
        self.assertRemoved("AB:CD:12:34:56:78:9A:BC")

    def test_ids(self):
        self.assertRemoved("12345678-1234-1234-1234-123456789012")  # all-digit GUID (heard 2026-12-19)
        self.assertRemoved("{3f2504e0-4f89-11d3-9a0c-0305e82c3301}")
        self.assertRemoved("3F2504E0-4F89-11D3-9A0C-0305E82C3301")
        self.assertRemoved("3f2504e0-4f89")
        self.assertRemoved("01ARZ3NDEKTSV4RRFFQ69G5FAV")  # ULID
        self.assertRemoved("V1StGXR8_Z5jdHi6B-myT")  # nano id
        self.assertRemoved("u_9f8e7d6c5b4a")
        self.assertRemoved("00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")  # trace id

    def test_id_joined_to_a_word_goes_with_its_joiner(self):
        self.assertEqual(remove_secrets("Open doc_3f2504e0-4f89-11d3-9a0c-0305e82c3301 now.")[0], "Open doc now.")
        self.assertEqual(remove_secrets("Bold **3f2504e0-4f89-11d3-9a0c-0305e82c3301** here.")[0], "Bold here.")

    def test_guid_folder_in_a_path_is_not_said(self):
        self.assertEqual(speak_path(r"C:\data\3f2504e0-4f89-11d3-9a0c-0305e82c3301\report.json"), "data, report.json")
        self.assertEqual(speak_path("C:\\runs\\3f2504e0-4f89-11d3-9a0c-0305e82c3301\\"), "runs")

    def test_jwt(self):
        self.assertRemoved("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U")

    def test_random_base64_token(self):
        self.assertRemoved("q8Zt3Lr0Xv5Kp2Wm9Ny4Bc7Ds1Fh6Gj")

    def test_ordinary_text_is_kept(self):
        for text in (
            "Use gpt-4o-mini-tts-2025-03-20 for this, released 2026-11-30 at 15:10.",
            "Call 1800-1234-5678 about the decade-old facade and the 16000 bytes.",
            "test_running_app_ignores_marked_test_writes and aurora-doc-gen-api-source",
            "The deadbeef and cafe words, version 3.12.1, Windows 11, model v2.",
            "See the summary sheet in US BOP 20261112a, and AK66 in 20261020a.",
        ):
            self.assertEqual(remove_secrets(text), (text, 0))

    def test_paragraph_keeps_words_around_a_key(self):
        cleaned = TextCleaner().clean("Set the key to `sk-abcdefghijklmnop1234567890` and restart the app afterwards.")
        self.assertEqual(cleaned, "Set the key to and restart the app afterwards.")


if __name__ == "__main__":
    unittest.main()
