# CLAUDE.md

Notes for AI coding assistants working in this repo. User-facing docs are in `README.md`.

## What this is

AI Listener: a Windows tray app that reads copied text aloud with OpenAI text-to-speech.
Flow: clipboard monitor → text cleaner → chunker → text queue → TTS worker (audio store or OpenAI) → audio queue → playback worker (pygame).

## Run, test, lint

- Python 3.12 in `.venv` (Windows). Run: `.venv\Scripts\python main.py`, or `Start AI Listener.vbs` for the silent launcher.
- Tests: `.venv\Scripts\python -m unittest discover -s tests -t .` (standard-library unittest, no extra dependency). The live clipboard tests use the real Windows clipboard (restored afterwards) and skip themselves while the PC is locked. Tests log to a temp folder, never to `logs/`. Test writes go through `tests/clipboard_helpers.copy_marked`, which adds the `AIListener.IgnoreThisCopy` format; the real app ignores marked writes (`honor_ignore_marker`), so never use plain `pyperclip.copy` in tests. pytest is installed in the venv only (not in requirements).
- Lint with Ruff from the venv: `.venv\Scripts\ruff check . --exclude tracker`. The repo is lint-clean; keep it that way. Intentional catch-all handlers carry `# noqa: BLE001` with a reason.
- Usage analytics: `python scripts/metrics_report.py --monthly --by-model` (or `--daily`); runs from any folder.

## Investigating delays or errors

- `logs/app.log` is large (tens of thousands of lines, never rotated). Don't read it whole: group it with a short script (count non-INFO messages; time "Queuing document" → "Playing chunk 1/" per doc; "TTS synthesis completed in Ns"). Its timestamps are local time (IST); `logs/metrics.log` timestamps are UTC.
- Known delay causes (logs 2026-11-30 to 12-13): a copy made while something plays waits its turn (by design, typical 6 s, p90 ~34 s); OpenAI stalls about once a day and the request is cut off by the read timeout (`READ_TIMEOUT_SEC`, 15 s) and retried. Idle copies start in ~3 s (store hits at once). Writing a store JSON takes ~3 ms.
- Ctrl+C and right-click Copy are indistinguishable to the app (both are one `WM_CLIPBOARDUPDATE`); look elsewhere for per-method delays.
- `audio_store/*.json` holds the full text of everything the user has copied. Ask before reading it, and print only counts or masked fragments, never whole texts or values.

## Behaviour that must not regress

- **Every copy is read**, including copying the same text again. Detection uses the Windows clipboard sequence number (`GetClipboardSequenceNumber`), because comparing text cannot see an identical re-copy. Identical text within `REPEAT_COPY_DEBOUNCE_SECONDS` (3 s) counts once.
- **Clipboard restores are ignored**: Wispr Flow (the user's voice typing tool) writes the dictation, pastes it, then puts the previous clipboard back about a second later. The dictation must be read; the restore must not (`RESTORE_WINDOW_SECONDS`, logic in `CopyFilter`). Restores also come 15-60 s late or after several changes, so text seen on the clipboard in the last `RECENT_TEXT_SECONDS` (5 min) is ignored when a background program writes it back (clipboard owner process is neither the foreground process nor a child of it, or no owner; WebView2 apps such as Teams, new Outlook and WhatsApp copy from a `msedgewebview2.exe` child); the user's own re-copy from the app in front is still read. Each clipboard log line names the writer and the app in front ("from X, in front Y").
- **No polling or sleep loops.** The clipboard monitor is event-driven (`AddClipboardFormatListener` on a hidden top-level window with a message loop); workers block on their queues and stop on a `None` marker; playback waits on a stop event. Keep shutdown prompt.
- **Stuck playback is reported, not hidden**: on 2026-12-22 pygame kept saying a 7 s clip was busy for minutes and every later copy queued behind it in silence (Stop did not help). Cause that day: the default output, a USB headset, accepted audio but never played it; a fresh process stuck the same way on it, while the other outputs finished a test clip (pass `devicename=` to `pygame.mixer.init` to test one). `music.get_pos()` keeps rising while stuck, so it cannot detect this. The playback loop compares time spent playing (pauses excluded) with the clip length; past `STALL_GRACE_SECONDS` (5 s) it logs one warning and shows a 5 s pop-up (`ControlPanel.toast`). The user's manual fix is switching the Windows output to the speakers and back (also clears YouTube on the same headset). `AUTO_RECOVER_STALLED_PLAYBACK` (reopen the default output and replay, then each other output in turn, staying on the first that works) stays False until the user says to enable it; they are first watching how often "Playback stuck" appears in the log (`tests/test_stuck_playback.py`).
- **Windows session end** (`WM_ENDSESSION` on the listener window) is logged and calls the same run-once `stop_services` as Exit.
- **A new copy never interrupts playback.** Copies queue and play in copy order. (The tray's "Replay Current Document" does stop and restart on purpose.) Skip drops only the document being played (its later chunks too, even ones still being synthesized) and keeps the rest of the queue; Stop Audio clears everything (`tests/test_skip.py`).
- **Paused monitoring is visible**: the tray icon (drawn in `ui/icon_art.py`) turns grey and the tooltip says "Paused".
- **One audio store, no duplicates**: `audio_store/<key>.mp3` plus `<key>.json` metadata. Key = SHA-256 of chunk text, model, voice and speed (`utils/hashing.py`). Audio is generated into `<key>.<id>.part` and renamed into place; leftover `.part` files are deleted at startup. Changing model, voice or speed changes keys, so old audio is not reused.
- Clipboard read errors are logged every time; a failed read is retried a few times on a timer. A read that comes back empty, or during which the clipboard changed again, is treated as caught mid-write and re-checked 50 ms later instead of being marked handled. Logs are not rotated or capped by choice.
- **Paths and secrets are not read in full** (`services/speech_filters.py`): a copy that is only Windows paths is read as the last folder, or "folder, file" (and is exempt from the minimum length); paths inside prose are shortened the same way. API keys, hex hashes (plain, hyphen- or colon-separated), JWTs and random-looking tokens are removed from the spoken text; never log the removed values.
- Cost estimates come from `utils/pricing.py` (rates and sources in its docstring); `scripts/metrics_report.py` shows logged and recalculated spend.

## Settings and secrets

- `.env` holds `OPENAI_API_KEY`. Never print, log or commit its values; inspect key names only.
- Keep `ACTIVE_MODEL` pinned to a dated snapshot (currently `gpt-4o-mini-tts-2025-03-20`). The bare `gpt-4o-mini-tts` alias has stalled and dropped words in the past.

## Files that stay local

`audio_store/`, `logs/` (`metrics.log` is the long-term usage record; keep it), `.env`, `.venv/`. Personal task notes go in `tracker/`, which is excluded through `.git/info/exclude` rather than `.gitignore`.

## Git

`main` is the base branch. Branch types: `feature/` or `bugfix/`.
