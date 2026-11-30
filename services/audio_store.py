"""Central audio store: one mp3 per cache key plus a JSON sidecar describing it.

Layout inside the store folder:
    <key>.mp3          the synthesized audio
    <key>.json         metadata (text, model, voice, speed, size, timestamps, use count)
    <key>.<id>.part    audio being written; renamed to <key>.mp3 when complete
"""

import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from utils.logger import get_logger


def _utc_now() -> str:
    """Returns the current UTC time as an ISO 8601 string."""
    return datetime.now(UTC).isoformat(timespec="seconds")


class AudioStore:
    """Stores and finds synthesized audio by cache key, without duplicate copies."""

    def __init__(self, store_dir: Path, enabled: bool = True):
        """Creates the store folder and removes partial files left by an earlier run."""
        self.store_dir = Path(store_dir)
        self.enabled = enabled
        self.logger = get_logger()
        self._lock = threading.Lock()
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self._remove_partial_files()

    def _audio_path(self, key: str) -> Path:
        return self.store_dir / f"{key}.mp3"

    def _meta_path(self, key: str) -> Path:
        return self.store_dir / f"{key}.json"

    def _remove_partial_files(self) -> None:
        """Deletes unfinished downloads; nothing can be playing them at startup."""
        for part in self.store_dir.glob("*.part"):
            try:
                part.unlink()
            except OSError as e:
                self.logger.debug(f"Could not remove partial audio file {part.name}: {e}")

    def find(self, key: str, info: dict) -> Path | None:
        """Returns the stored audio for a key and records the reuse, or None on a miss."""
        if not self.enabled:
            return None
        audio = self._audio_path(key)
        if not (audio.exists() and audio.stat().st_size > 0):
            self.logger.info(f"Audio store MISS for key: {key[:8]}...")
            return None

        self.logger.info(f"Audio store HIT for key: {key[:8]}...")
        meta = self._read_meta(key)
        if meta is None:
            # Audio stored before sidecars existed: backfill what is known now.
            created = datetime.fromtimestamp(audio.stat().st_mtime, UTC)
            meta = {**self._base_meta(key, info, audio), "created_at": created.isoformat(timespec="seconds"), "use_count": 0}
        meta["use_count"] = int(meta.get("use_count", 0)) + 1
        meta["last_used_at"] = _utc_now()
        self._write_meta(key, meta)
        return audio

    def new_partial_path(self, key: str) -> Path:
        """Returns a unique temporary path in the store for audio about to be generated."""
        return self.store_dir / f"{key}.{uuid.uuid4().hex[:8]}.part"

    def commit(self, key: str, partial_path: Path, info: dict) -> Path:
        """Moves finished audio into place under its key and writes its metadata."""
        target = self._audio_path(key)
        try:
            os.replace(partial_path, target)
        except PermissionError as e:
            # The key's file is open elsewhere (only possible with the cache disabled):
            # play the partial file; it is removed at the next startup.
            self.logger.warning(f"Could not replace stored audio {key[:8]} ({e}); using temporary file.")
            return partial_path

        now = _utc_now()
        meta = {**self._base_meta(key, info, target), "created_at": now, "last_used_at": now, "use_count": 1}
        self._write_meta(key, meta)
        self.logger.info(f"Saved audio to store: {key[:8]}...")
        return target

    @staticmethod
    def _base_meta(key: str, info: dict, audio: Path) -> dict:
        text = info.get("text", "")
        return {
            "key": key,
            "model": info.get("model"),
            "voice": info.get("voice"),
            "speed": info.get("speed"),
            "chars": len(text),
            "bytes": audio.stat().st_size,
            "text": text,
        }

    def _read_meta(self, key: str) -> dict | None:
        path = self._meta_path(key)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            self.logger.debug(f"Unreadable metadata for {key[:8]}: {e}")
            return None

    def _write_meta(self, key: str, meta: dict) -> None:
        path = self._meta_path(key)
        tmp = path.with_suffix(".json.tmp")
        try:
            with self._lock:
                tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, path)
        except OSError as e:
            self.logger.debug(f"Could not write metadata for {key[:8]}: {e}")
