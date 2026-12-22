# AI Listener

A production-quality standalone Python desktop utility that runs continuously in the background, automatically converting copied text (from ChatGPT, GitHub Copilot, Claude, README files, Markdown documents, etc.) into high-quality speech using OpenAI TTS.

It acts like an **audiobook reader for AI-generated content**, allowing you to press `Ctrl+A + Ctrl+C` on any text output and immediately start listening while continuing to work.

---

## 🌟 Key Features

- 🎧 **Automatic Background Listening**: Continuously monitors the system clipboard; no manual button pressing required.
- 🧹 **AI-Optimized Preprocessing Pipeline**: Strips code fences, markdown headers, raw URLs, tables, HTML tags, and non-speech symbols while preserving clean natural speech flow. A copied Windows path is read as just its last folder, or "folder, file name". API keys, hashes (plain or hyphenated) and JWTs inside a paragraph are left out; the rest of the paragraph is read.
- ⚡ **Producer-Consumer Audio Streaming**: Chunks long documents into sentence-boundary-aware segments and begins audio playback for Chunk 1 immediately while Chunk 2 synthesizes in the background.
- 💾 **Smart Disk Caching**: Computes SHA-256 hashes based on text, model, voice, and playback speed to eliminate redundant OpenAI API calls.
- ⏸️ **System Tray Controls**: Minimal tray icon supporting Monitoring Toggle (Active/Paused), Pause Audio, Resume Audio, Skip Document, Replay Document, Stop Audio, and Exit.
- 📊 **Structured Metrics & Token Tracker**: Logs structured JSON metrics (`logs/metrics.log`) tracking total characters, estimated tokens, words, payload sizes, API costs, and model usage per request.
- 🛡️ **Graceful Error Handling & Startup Validation**: Validates the OpenAI API key on startup and provides desktop notifications for misconfigurations.

---

## 🏗️ Architecture Overview

```text
Copy Text (Ctrl+A + Ctrl+C)
          │
          ▼
┌─────────────────────────┐
│   Clipboard Monitor     │ ──(Windows change events; every copy, even of the same text; length < 50 skipped)
└────────────┬────────────┘
             │
             ▼
┌─────────────────────────┐
│      Text Cleaner       │ ──(Strip code blocks, tables, URLs, headers)
└────────────┬────────────┘
             │
             ▼
┌─────────────────────────┐
│      Text Chunker       │ ──(Sentence-boundary splitting ~3000 chars)
└────────────┬────────────┘
             │
             ▼
      [ text_queue ]
             │
             ▼
┌─────────────────────────┐
│     Worker A: TTS       │ ──(Check audio store / Call OpenAI API)
└────────────┬────────────┘
             │
             ▼
     [ audio_queue ]
             │
             ▼
┌─────────────────────────┐
│   Worker B: Playback    │ ──(Stream MP3 audio via Pygame)
└─────────────────────────┘
```

### Copying, replay and the audio store

- Every copy is read aloud, including copying the same text again. A re-copy of identical text within 3 seconds counts as one copy (a double Ctrl+C).
- Copies are queued and played in order; a new copy never interrupts the document that is playing.
- Voice-typing tools such as Wispr Flow put the dictated text on the clipboard, paste it, then put your previous clipboard back. The dictated text is read; the clipboard going back to the text it held just before, within 5 seconds, is ignored.
- The app does not poll: a hidden window receives a Windows notification on every clipboard change. The same window hears Windows shutting down, restarting or signing out, so the app logs it and stops its workers cleanly.
- Audio lives in one folder, `audio_store/`: `<key>.mp3` plus `<key>.json` (text, model, voice, speed, size, created, last used, use count). The key is a SHA-256 of chunk text, model, voice and speed, so re-copied text plays from the store without calling the API.
- While monitoring is paused, the tray icon turns grey and its tooltip says "Paused".

---

## ⚙️ Installation & Setup

### Prerequisites

- Python 3.12+
- Valid OpenAI API Key with access to Audio TTS endpoints.

### Setup Instructions

1. **Clone or Navigate to the Workspace**:

   ```bash
   cd pyvoicer
   ```

2. **Install Dependencies**:

   ```bash
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables**:
   Copy `.env.example` to `.env` and enter your OpenAI API key:

   ```bash
   cp .env.example .env
   ```

   Edit `.env`:

   ```env
   OPENAI_API_KEY="sk-proj-xxxxxxxxxxxxxxxxxxxx"
   ACTIVE_MODEL="tts-1"
   AI_VOICE="alloy"
   TTS_SPEED="1.0"

   MIN_TEXT_LENGTH=50
   CHUNK_SIZE=3000
   ENABLE_CACHE=true

   # Prevent Python bytecode compilation (.pyc / __pycache__)
   PYTHONDONTWRITEBYTECODE=1

   AUDIO_STORE_DIR="audio_store"
   LOG_DIR="logs"
   ```

4. **Run the Application**:

   ```bash
   python main.py
   ```

   For day-to-day use, double-click `Start AI Listener.vbs` (it runs `.venv\Scripts\pythonw.exe main.py` with no console window). To get a desktop shortcut, right-click the `.vbs` file, choose **Send to → Desktop (create shortcut)**, then in the shortcut's **Properties → Change Icon** pick `assets\ai-listener.ico`.

---

## 🎛️ System Tray Options

When running, AI Listener operates quietly in your system tray.

**Left-click** the icon for a panel of large square buttons: Replay, Skip, Pause/Resume audio, Stop audio, Pause/Resume monitoring and Close. The panel closes after a button is pressed, when you click elsewhere, on Escape, or after 30 seconds.

**Right-click** the icon for the full menu, which is the only place with Exit:

- ⏸️ **Pause / Resume Monitoring**: Temporarily disable clipboard detection. While paused the tray icon (an orange-to-pink waveform) turns grey and the tooltip says "Paused".
- ⏯️ **Pause Audio / Resume Audio**: Pause or unpause playback.
- ─── *(Line Divider)* ───
- ⏭️ **Skip Current Document**: Instantly stop the document being read and move on to the next one; documents copied after it stay queued. (Stop Audio clears the whole queue.)
- 🔁 **Replay Current Document**: Re-chunk and replay the last copied document.
- ─── *(Line Divider)* ───
- ⏹️ **Stop Audio**: Immediately clear all pending playback queues and stop audio.
- ❌ **Exit**: Cleanly shut down background workers and exit without errors.

**Stuck playback:** if a clip is still "playing" 5 seconds after its own length (pauses not counted), the sound system has stopped moving, usually after the Windows sound output changed. AI Listener logs a warning in `logs/app.log` and shows a small notice at the bottom right for 5 seconds; restart the app to clear it. Switching the Windows sound output to another device and back also clears it. Automatic recovery is written but switched off (`AUTO_RECOVER_STALLED_PLAYBACK` in `services/audio_player.py`): when on, it reopens the default output and replays the clip, then tries each other output in turn and stays on the first that works until the app restarts.

---

## 🧪 Testing

Automated tests (standard-library `unittest`, no extra packages):

```bash
python -m unittest discover -s tests -t . -v
```

They cover the copy filter (re-copy replay, double Ctrl+C, Wispr Flow-style clipboard restores), the event-driven clipboard listener against the real Windows clipboard (restored afterwards; skipped while the PC is locked), Windows session-end handling, the audio store and queue order, prompt shutdown, the tray icon colours, and pricing. Test logs go to a temporary folder, never to `logs/`. The tests' clipboard writes carry a private marker format (`AIListener.IgnoreThisCopy`), so an AI Listener running on the same PC stays silent while they run. `pytest tests` works too if pytest is installed in the venv.

---

## 📊 Usage & Metrics Tracking

AI Listener maintains two log files inside `logs/`:

1. `logs/app.log`: General application events, error tracking, and startup logs.
2. `logs/metrics.log`: JSON-line structured metrics format containing:
   - `timestamp`
   - `char_count`
   - `word_count`
   - `estimated_tokens`
   - `audio_bytes`
   - `duration_sec`
   - `model` & `voice`
   - `cache_hit` status
   - `estimated_cost_usd`

Only fresh OpenAI generations are logged; audio replayed from the store makes no API call and no entry.

Summarise usage with the bundled report (totals, plus optional breakdowns; it also flags truncated responses):

```bash
python scripts/metrics_report.py                        # totals: requests, characters, estimated spend, audio length
python scripts/metrics_report.py --monthly --by-model   # per month and per model, with cost per audio minute
python scripts/metrics_report.py --daily                # per day
```

`estimated_cost_usd` is the app's own estimate, not an OpenAI invoice. For gpt-4o-mini-tts it is about $0.015 per minute of generated audio plus a small text-input charge (see `utils/pricing.py` for rates and sources); the report also recalculates older entries with the current rates.

---

## 📁 Project Structure

```text
AI_listener/
├── main.py                   # Application entry point & startup validation
├── scripts/
│   └── metrics_report.py     # Usage and cost summary from logs/metrics.log
├── Start AI Listener.vbs     # Silent launcher (desktop shortcut target)
├── CLAUDE.md                 # Notes for AI coding assistants
├── tests/                    # Automated tests (python -m unittest discover -s tests -t .)
├── .env                      # Environment variables & secrets (ignored)
├── .env.example              # Configuration template
├── requirements.txt          # Dependencies list
├── README.md                 # Project documentation
│
├── assets/
│   ├── ai-listener.ico       # Desktop shortcut icon (from icon-desktop.svg)
│   ├── icon-desktop.svg      # Clipboard + sound waves
│   └── icon-tray.svg         # Waveform; reference for ui/icon_art.py
│
├── services/
│   ├── clipboard_monitor.py  # Event-driven clipboard listener & copy filter
│   ├── text_cleaner.py       # Markdown & AI text preprocessor
│   ├── speech_filters.py     # Short spoken paths; drops keys, hashes and JWTs
│   ├── chunker.py            # Sentence-boundary text splitter
│   ├── audio_store.py        # Central audio store (one mp3 + JSON per hash key)
│   ├── openai_tts.py         # OpenAI TTS API integration & key validation
│   └── audio_player.py       # Pygame audio player & state controls
│
├── workers/
│   ├── tts_worker.py         # Worker A: TTS generation & audio store lookup
│   ├── playback_worker.py    # Worker B: Sequential audio playback
│   └── pipeline.py           # Pipeline manager orchestrating streaming
│
├── ui/
│   ├── tray_icon.py          # System tray icon & context menu interface
│   └── icon_art.py           # Draws the tray icon (active and greyed-out paused)
│
└── utils/
    ├── config_loader.py      # Environment configuration dataclass
    ├── logger.py             # Structured logger & metrics collector
    ├── pricing.py            # TTS cost estimate
    └── hashing.py            # SHA-256 cache key generator
```
