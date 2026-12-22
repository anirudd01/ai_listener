"""Summarizes logs/metrics.log: requests, characters, estimated spend and seconds of generated audio.

Only fresh OpenAI generations are logged; audio replayed from the store makes no API call and no entry.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

# Run as a plain script from any folder: make the repo root importable and the default log path absolute.
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from utils.pricing import MP3_BYTES_PER_SEC, estimate_cost_usd

# Same rule as services/openai_tts.py: below 150 bytes per char at 1x speed means a cut-off stream
MIN_BYTES_PER_CHAR_AT_1X = 150


def format_seconds(seconds: float) -> str:
    """Formats seconds as 'Hh Mm Ss'."""
    s = round(seconds)
    return f"{s // 3600}h {s % 3600 // 60}m {s % 60}s"


def new_group() -> list:
    """Returns an empty group: requests, characters, logged cost, recalculated cost, audio seconds."""
    return [0, 0, 0.0, 0.0, 0.0]


def main() -> None:
    """Reads metrics log lines and prints cost and audio-duration totals."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", default=str(REPO_ROOT / "logs" / "metrics.log"), help="metrics log file")
    parser.add_argument("--daily", action="store_true", help="also print a per-day breakdown")
    parser.add_argument("--monthly", action="store_true", help="also print a per-month breakdown")
    parser.add_argument("--by-model", action="store_true", help="also print a per-model breakdown")
    args = parser.parse_args()

    path = Path(args.path)
    if not path.exists():
        print(f"Metrics file not found: {path}")
        return

    total = new_group()
    total_wait = 0.0
    bad_lines = 0
    truncated = []
    daily = defaultdict(new_group)
    monthly = defaultdict(new_group)
    by_model = defaultdict(new_group)

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            bad_lines += 1
            continue

        cost = float(entry.get("estimated_cost_usd", 0.0))
        audio_bytes = int(entry.get("audio_bytes", 0))
        audio_sec = audio_bytes / MP3_BYTES_PER_SEC
        char_count = int(entry.get("char_count", 0))
        model = entry.get("model", "?")
        recalc = estimate_cost_usd(model, char_count, audio_bytes)
        total_wait += float(entry.get("duration_sec", 0.0))

        speed = max(float(entry.get("speed", 1.0)), 0.25)
        if char_count and audio_bytes / char_count < MIN_BYTES_PER_CHAR_AT_1X / speed:
            truncated.append(entry)

        timestamp = entry.get("timestamp", "")
        for group in (total, daily[timestamp[:10]], monthly[timestamp[:7]], by_model[model]):
            group[0] += 1
            group[1] += char_count
            group[2] += cost
            group[3] += recalc
            group[4] += audio_sec

    requests, chars, logged_cost, recalc_cost, audio = total
    print(f"Metrics file        : {path}")
    print(f"TTS requests        : {requests}")
    print(f"Characters sent     : {chars:,}")
    print(f"Spend, as logged    : ${logged_cost:.4f}  [estimate written at request time]")
    print(f"Spend, recalculated : ${recalc_cost:.4f}  [current pricing, see utils/pricing.py]")
    print(f"Audio generated     : {audio:,.1f} sec ({format_seconds(audio)})  [from audio_bytes]")
    print(f"API wait time       : {total_wait:,.1f} sec ({format_seconds(total_wait)})  [sum of duration_sec]")
    if bad_lines:
        print(f"Unparseable lines   : {bad_lines}")

    if truncated:
        print(f"\nWARNING: {len(truncated)} request(s) returned truncated audio (paid for, not delivered):")
        for e in truncated:
            print(f"  {e['timestamp']}  {e['char_count']} chars -> {e['audio_bytes']} bytes "
                  f"({e['audio_bytes'] / MP3_BYTES_PER_SEC:.1f}s audio, took {e['duration_sec']}s)")

    if args.monthly:
        print_breakdown("Month", monthly)
    if args.by_model:
        print_breakdown("Model", by_model)
    if args.daily:
        print_breakdown("Date", daily)


def print_breakdown(label: str, groups: dict) -> None:
    """Prints requests, characters, logged and recalculated cost, and audio length for each group."""
    width = max(len(label), *(len(k) for k in groups))
    print(f"\n{label:<{width}}   Requests   Characters    Logged    Recalc.        Audio")
    for key in sorted(groups):
        n, chars, cost, recalc, sec = groups[key]
        print(f"{key:<{width}}   {n:>8}   {chars:>10,}   ${cost:>7.2f}   ${recalc:>7.2f}   {format_seconds(sec):>10}")


if __name__ == "__main__":
    main()
