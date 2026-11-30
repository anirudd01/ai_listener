# CLAUDE.md

Notes for AI coding assistants working in this repo. User-facing docs are in `README.md`.

## What this is

AI Listener: a Windows tray app that reads copied text aloud with OpenAI text-to-speech.
Flow: clipboard monitor → text cleaner → chunker → text queue → TTS worker (audio store or OpenAI) → audio queue → playback worker (pygame).

## Run, test, lint

- Python 3.12 in `.venv` (Windows). Run: `.venv\Scripts\python main.py`, or `Start AI Listener.vbs` for the silent launcher.
- `test_app.py` exercises cleaner, chunker, hashing and config, then opens blocking Tk dialogs; call its individual `test_*` functions to skip the dialogs.
- Lint with Ruff from the venv: `.venv\Scripts\ruff check <files>`. Older files carry style findings (Optional, import order); fix only what a change introduces.
- Usage analytics: `python metrics_report.py --monthly --by-model` (or `--daily`).

## Behaviour that must not regress

- **Every copy is read**, including copying the same text again. Detection uses the Windows clipboard sequence number (`GetClipboardSequenceNumber`), because comparing text cannot see an identical re-copy. Identical text within `REPEAT_COPY_DEBOUNCE_SECONDS` (3 s) counts once.
- **A new copy never interrupts playback.** Copies queue and play in copy order. (The tray's "Replay Current Document" does stop and restart on purpose.)
- **Paused monitoring is visible**: the tray icon (drawn in `ui/icon_art.py`) turns grey and the tooltip says "Paused".
- **One audio store, no duplicates**: `audio_store/<key>.mp3` plus `<key>.json` metadata. Key = SHA-256 of chunk text, model, voice and speed (`utils/hashing.py`). Audio is generated into `<key>.<id>.part` and renamed into place; leftover `.part` files are deleted at startup. Changing model, voice or speed changes keys, so old audio is not reused.
- Clipboard read errors are logged every time (they occur while the PC is locked or asleep and recover by themselves). Logs are not rotated or capped by choice.

## Settings and secrets

- `.env` holds `OPENAI_API_KEY`. Never print, log or commit its values; inspect key names only.
- Keep `ACTIVE_MODEL` pinned to a dated snapshot (currently `gpt-4o-mini-tts-2025-03-20`). The bare `gpt-4o-mini-tts` alias has stalled and dropped words in the past.

## Files that stay local

`audio_store/`, `logs/` (`metrics.log` is the long-term usage record; keep it), `.env`, `.venv/`. Personal task notes go in `tracker/`, which is excluded through `.git/info/exclude` rather than `.gitignore`.

## Git

`main` is the base branch. Branch types: `feature/` or `bugfix/`.
