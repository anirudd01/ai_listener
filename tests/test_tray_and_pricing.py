"""Tray icon state, pricing estimate, and the text cleaning and chunking path."""

import unittest

from services.chunker import TextChunker
from services.text_cleaner import TextCleaner
from ui.tray_icon import SystemTrayApp
from utils.pricing import estimate_cost_usd


class FakeIcon:
    icon = None
    title = ""

    def update_menu(self):
        pass


class TrayIconTest(unittest.TestCase):
    def test_grey_when_paused_coloured_when_active(self):
        state = [True]
        app = SystemTrayApp(
            lambda: state.__setitem__(0, False), lambda: state.__setitem__(0, True), lambda: state[0],
            *[lambda: None] * 6,
        )
        app.icon = FakeIcon()
        app._toggle_monitoring()
        r, g, b, _ = app.icon.icon.getpixel((28, 32))
        self.assertLess(max(r, g, b) - min(r, g, b), 15)
        self.assertIn("Paused", app.icon.title)
        app._toggle_monitoring()
        r, g, b, _ = app.icon.icon.getpixel((28, 32))
        self.assertGreater(r, b + 40)
        self.assertTrue(app.icon.title.endswith("Active"))


class PricingTest(unittest.TestCase):
    def test_token_model_charges_by_audio_minute(self):
        one_minute_of_audio = 16000 * 60
        self.assertAlmostEqual(estimate_cost_usd("gpt-4o-mini-tts-2025-03-20", 0, one_minute_of_audio), 0.015)

    def test_tts1_models_charge_by_character(self):
        self.assertAlmostEqual(estimate_cost_usd("tts-1", 1_000_000, 0), 15.0)
        self.assertAlmostEqual(estimate_cost_usd("tts-1-hd", 1_000_000, 0), 30.0)


class TextPathTest(unittest.TestCase):
    def test_cleaner_drops_code_blocks(self):
        cleaned = TextCleaner().clean("# Title\n\nKeep this sentence.\n\n```python\nprint('drop me')\n```\n")
        self.assertIn("Keep this sentence", cleaned)
        self.assertNotIn("drop me", cleaned)

    def test_chunker_respects_size(self):
        text = " ".join(f"Sentence number {i} adds a little more text." for i in range(40))
        chunks = TextChunker(chunk_size=200).chunk_text(text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 200 for c in chunks))


if __name__ == "__main__":
    unittest.main()
