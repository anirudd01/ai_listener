"""Speech filters: say only the end of Windows paths, and leave keys, hashes and tokens out.

Pure text functions, no logging of the removed values (they may be secrets).
"""

import itertools
import re

# --- Windows paths -------------------------------------------------------------------------------

# A whole line that is a Windows path: drive (C:\ or C:/) or UNC (\\server\share), optionally quoted
# as Explorer's "Copy as path" does. Spaces are allowed because the whole line is the path.
_PATH_LINE = re.compile(r'^"?(?:[A-Za-z]:[\\/]?|\\\\[^\\/\s"]+[\\/][^\\/"]*)[^<>"|?*\r\n]*"?$')
# A path inside prose: quoted (may contain spaces), or unquoted (ends at the first space).
_QUOTED_PATH = re.compile(r'"((?:[A-Za-z]:[\\/]|\\\\[^\\/\s"]+[\\/])[^"\r\n]*)"')
_INLINE_PATH = re.compile(r'(?<![\w/\\])(?:[A-Za-z]:[\\/]|\\\\[\w.$-]+\\)[^\s"\'<>|*?`]*')
_FILE_NAME = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def speak_path(path: str) -> str:
    """Returns the part of a path worth saying: 'folder, file.ext' for a file, else the last folder."""
    path = path.strip().strip('"')
    is_folder = path.endswith(("\\", "/"))
    parts = [p for p in re.split(r"[\\/]+", path) if p]
    # Folders named by a GUID, hash or token are not worth saying: name the folder above instead.
    parts = [p for p in parts if remove_secrets(p)[0].strip(" .") == p.strip(" .")] or parts[:1]
    if not parts:
        return path
    last = parts[-1]
    if re.fullmatch(r"[A-Za-z]:", last):
        return f"{last[0].upper()} drive"
    if not is_folder and _FILE_NAME.search(last) and len(parts) >= 2 and not parts[-2].endswith(":"):
        return f"{parts[-2]}, {last}"
    return last


def describe_path_copy(text: str) -> str | None:
    """If the copied text is only Windows paths (one per line), returns what to say; otherwise None."""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines or not all(_PATH_LINE.match(line) for line in lines):
        return None
    return " ".join(f"{speak_path(line)}." for line in lines)


def shorten_inline_paths(text: str) -> str:
    """Replaces Windows paths inside prose with their spoken short form."""
    text = _QUOTED_PATH.sub(lambda m: speak_path(m.group(1)), text)

    def _short(match: re.Match) -> str:
        raw = match.group(0)
        trailing = len(raw) - len(raw.rstrip(".,;:)"))
        core = raw[: len(raw) - trailing] if trailing else raw
        return speak_path(core) + raw[len(core):]

    return _INLINE_PATH.sub(_short, text)


# --- Keys, hashes and tokens --------------------------------------------------------------------

_SECRET_PATTERNS = [
    # JWT: header.payload.signature, header and payload are base64url JSON starting with "eyJ".
    re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"),
    # Well-known API key formats (OpenAI/Anthropic/Stripe style, GitHub, AWS, Google, Slack).
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    # GUIDs in the 8-4-4-4-12 shape, even all digits, optionally in braces. May follow a word joined
    # by "_" or "-" (doc_<guid>): the joiner goes too, so "doc" is said rather than "doc underscore".
    re.compile(
        r"(?:(?<=[A-Za-z0-9])[_-]|(?<![A-Za-z0-9_-]))\{?[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}?"
        r"(?![A-Za-z0-9])"
    ),
    # Hex groups joined by hyphens or colons (fingerprints, trace ids), with at least one digit and letter.
    re.compile(
        r"(?:(?<=[A-Za-z0-9])_|(?<![A-Za-z0-9_]))(?=[0-9A-Fa-f:-]*\d)(?=[0-9A-Fa-f:-]*[A-Fa-f])"
        r"[0-9A-Fa-f]{2,}(?:[-:][0-9A-Fa-f]{2,}){3,}(?![A-Za-z0-9])"
    ),
    # Plain hex hashes of 7+ characters (short git hashes up to SHA-256), with a digit and a letter,
    # plus any hex groups hyphened on ("3f2504e0-4f89"). Date-stamped labels such as "20261112a"
    # (a version letter after a date) are kept.
    re.compile(
        r"\b(?:0x)?(?!(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:[0-3]\d)?[A-Fa-f]{1,2}\b)"
        r"(?=[0-9A-Fa-f]*\d)(?=[0-9A-Fa-f]*[A-Fa-f])[0-9A-Fa-f]{7,}(?:-[0-9A-Fa-f]{2,})*\b"
    ),
]
# Candidate random tokens (base64, base32, ULIDs, nano ids, random keys); _looks_random decides.
_LONG_TOKEN = re.compile(r"(?<![\w+/=-])[A-Za-z0-9][A-Za-z0-9_+/=-]{11,}")
# Random strings switch between letters and digits often; words, identifiers and dates rarely do.
_MIN_LETTER_DIGIT_SWITCHES = 5


def _looks_random(token: str) -> bool:
    kinds = ["d" if c.isdigit() else "a" for c in token if c.isalnum()]
    switches = sum(1 for a, b in itertools.pairwise(kinds) if a != b)
    return switches >= _MIN_LETTER_DIGIT_SWITCHES


def remove_secrets(text: str) -> tuple[str, int]:
    """Removes API keys, hashes and JWTs from text; returns the text and how many were removed."""
    removed = 0
    for pattern in _SECRET_PATTERNS:
        text, count = pattern.subn("", text)
        removed += count

    def _drop_random(match: re.Match) -> str:
        nonlocal removed
        if _looks_random(match.group(0)):
            removed += 1
            return ""
        return match.group(0)

    text = _LONG_TOKEN.sub(_drop_random, text)
    if removed:
        # Tidy what the removals leave behind: empty quotes/backticks/brackets and stray spaces.
        text = re.sub(r"(`|\"|')\s*\1", "", text)
        text = re.sub(r"(?<!\S)\*{2,6}(?!\S)", "", text)  # "**<id>**" leaves a bare "****"
        text = re.sub(r"\(\s*\)|\[\s*\]|\{\s*\}", "", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r"[ \t]+([.,;:!?])", r"\1", text)
    return text, removed
