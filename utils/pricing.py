"""Estimated OpenAI text-to-speech cost per request.

Sources (checked 2026-11-30, developers.openai.com model pages):
- gpt-4o-mini-tts: $0.60 per 1M text input tokens, $12.00 per 1M audio output tokens.
  OpenAI does not publish audio tokens per minute; its launch estimate is ~$0.015 per audio minute,
  which is what the audio part uses here.
- tts-1: $15 per 1M characters; tts-1-hd: $30 per 1M characters.
These are estimates for trend tracking, not an invoice.
"""

# OpenAI TTS returns 128 kbps MP3: 16,000 bytes per second of audio (measured on stored files).
MP3_BYTES_PER_SEC = 16000

TEXT_INPUT_USD_PER_1M_TOKENS = 0.60
AUDIO_OUTPUT_USD_PER_MINUTE = 0.015
CHARS_PER_TOKEN = 4.0
TTS1_USD_PER_1M_CHARS = 15.0
TTS1_HD_USD_PER_1M_CHARS = 30.0


def audio_seconds_from_bytes(audio_bytes: int) -> float:
    """Returns the audio length in seconds of an OpenAI TTS MP3 of the given size."""
    return audio_bytes / MP3_BYTES_PER_SEC


def estimate_cost_usd(model: str, char_count: int, audio_bytes: int) -> float:
    """Returns the estimated cost in USD of one TTS request."""
    name = model.lower()
    if name.startswith("tts-1-hd"):
        return char_count / 1_000_000 * TTS1_HD_USD_PER_1M_CHARS
    if name.startswith("tts-1"):
        return char_count / 1_000_000 * TTS1_USD_PER_1M_CHARS
    # Token-billed models (gpt-4o-mini-tts and its dated snapshots).
    text_cost = char_count / CHARS_PER_TOKEN / 1_000_000 * TEXT_INPUT_USD_PER_1M_TOKENS
    audio_cost = audio_seconds_from_bytes(audio_bytes) / 60 * AUDIO_OUTPUT_USD_PER_MINUTE
    return text_cost + audio_cost
