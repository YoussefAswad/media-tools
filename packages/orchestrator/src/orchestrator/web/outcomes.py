"""What a job did, in words.

The audit log records one row per step in the tools' own vocabulary ("dropped 2 foreign sub(s)
[fre, spa]"). The Overview shows one line per title instead. Wording this module does not
recognise is passed through as it was written, so a new kind of step shows up plainly rather
than disappearing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping

#: Language names for the codes that turn up in media files; anything else shows its code.
LANGUAGES = {
    "ara": "Arabic", "chi": "Chinese", "cze": "Czech", "dan": "Danish", "dut": "Dutch",
    "eng": "English", "fin": "Finnish", "fre": "French", "fra": "French", "ger": "German",
    "deu": "German", "gre": "Greek", "heb": "Hebrew", "hin": "Hindi", "hun": "Hungarian",
    "ind": "Indonesian", "ita": "Italian", "jpn": "Japanese", "kor": "Korean",
    "nor": "Norwegian", "pol": "Polish", "por": "Portuguese", "rum": "Romanian",
    "rus": "Russian", "spa": "Spanish", "swe": "Swedish", "tam": "Tamil", "tel": "Telugu",
    "tha": "Thai", "tur": "Turkish", "ukr": "Ukrainian", "vie": "Vietnamese", "zho": "Chinese",
}

#: a job's ``current_step`` -> what is happening to the file.
STEP_WORDS = {
    "ledger": "Recording the download",
    "quality-check": "Checking the tracks",
    "prune": "Cleaning up the file",
    "default-tracks": "Choosing the audio and subtitles",
    "seasonal-shift": "Renumbering the episode",
    "jellyfin": "Updating Jellyfin",
    "scan": "Scanning the library",
}

NOTHING = "Nothing to change"

#: an audit row's ``tool`` -> the part of the job it records.
TOOL_WORDS = {
    "ledger": "Download record",
    "quality-check": "Track check",
    "mkvprune": "File clean-up",
    "default-tracks": "Default tracks",
    "seasonal-shift": "Episode number",
    "jellyfin": "Jellyfin",
    "library": "Library scan",
}

#: The steps' own fixed phrases. Anything not here is shown as the step wrote it.
_DETAILS = {
    "nothing to prune/re-encode": NOTHING,
    "no offset config for show": "This show keeps its numbers",
    "no offset for this season": "This season keeps its numbers",
    "filename not SxxExx": "The file name has no episode number to change",
    "has the right number": "Already has TMDb's number",
    "TMDb does not have this episode yet": "TMDb does not have it yet, looking again tomorrow",
    "only new episodes are renumbered": "TMDb has another number, but only new files are renamed",
    "no findings": "No problems found",
    "already starts with the right tracks": "Already starts with the right tracks",
    "torrent not found in qBittorrent": "The download was no longer in qBittorrent",
    "library scan triggered (item not found)": "Asked Jellyfin to look for new files",
}

#: What was done -> what would be done, for a file that has not been touched yet.
_WOULD = {"removed": "remove", "made": "make", "converted": "convert",
          "repackaged": "repackage", "kept": "keep"}

_EPISODE = re.compile(r"S\d{2,}E\d{2,}")


def _languages(codes: str) -> str:
    names = list(dict.fromkeys(
        "untagged" if c == "und" else LANGUAGES.get(c, c)
        for c in (part.strip() for part in codes.split(",")) if c
    ))
    if len(names) > 3:
        return ""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _codecs(names: str) -> str:
    """'aac, opus' -> 'AAC and Opus'. Most codec names are initials; these two are words."""
    words = [n if (n := c.strip()).lower() not in ("opus", "vorbis") else n.capitalize()
             for c in names.split(",")]
    words = [w if w[:1].isupper() else w.upper() for w in words]
    return " and ".join(words)


def _dropped(noun: str):
    def words(m: re.Match[str]) -> str:
        n, langs = int(m[1]), _languages(m[2])
        what = " ".join(p for p in (langs, noun) if p)
        return f"removed {n} {what} track{'' if n == 1 else 's'}"
    return words


_RULES: list[tuple[re.Pattern[str], object]] = [
    (re.compile(r"dropped (\d+) audio track\(s\) \[(.*)\]"), _dropped("audio")),
    (re.compile(r"dropped (\d+) foreign sub\(s\) \[(.*)\]"), _dropped("subtitle")),
    (re.compile(r"dropped \d+ duplicate AC-3 compat track\(s\)"),
     lambda m: "removed a duplicate audio track"),
    (re.compile(r"make the AC-3 compat track default"),
     lambda m: "made the compatible audio track the default"),
    (re.compile(r"re-encode (\d+) audio track\(s\) \[(.*)\] → AC-3"),
     lambda m: f"converted {_codecs(m[2])} audio to AC-3"),
    (re.compile(r"remux → mkv"), lambda m: "repackaged as MKV"),
    (re.compile(r"kept all audio .*"), lambda m: "kept all audio"),
]


def _detail(action: Mapping) -> str:
    try:
        return (json.loads(action.get("after") or "{}") or {}).get("detail", "") or ""
    except (ValueError, TypeError, AttributeError):
        return ""


def _prune(detail: str) -> list[str]:
    out = []
    for part in detail.split("; "):
        for pattern, words in _RULES:
            if m := pattern.fullmatch(part.strip()):
                out.append(words(m))  # type: ignore[operator]
                break
        else:
            out.append(part.strip())
    return [p for p in out if p]


def _shift(detail: str) -> list[str]:
    numbers = _EPISODE.findall(detail.rpartition(" -> ")[2])
    return [f"renumbered to {numbers[0]}" if numbers else "renumbered"]


def _starts(detail: str) -> list[str]:
    """"start with jpn audio; start with eng subtitles" -> "starts with Japanese audio", ..."""
    return [re.sub(r"\b[a-z]{3}(?= (?:audio|subtitles)$)", lambda m: LANGUAGES.get(m[0], m[0]),
                   part.replace("start ", "starts ", 1))
            for part in detail.split("; ") if part]


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def step_text(action: Mapping) -> str:
    """What one step did, for the job's own page."""
    detail = _detail(action)
    if action["result"] == "fail":
        return (action.get("error") or detail or "No reason recorded").strip()
    if detail in _DETAILS:
        return _DETAILS[detail]
    if action["result"] == "ok" and action["tool"] == "mkvprune":
        return _sentence(", ".join(_prune(detail))) or "Done"
    if action["result"] == "ok" and action["tool"] == "default-tracks":
        return _sentence(", ".join(_starts(detail)))
    if action["result"] == "ok" and action["tool"] == "seasonal-shift":
        return _sentence(", ".join(_shift(detail)))
    if detail.startswith("findings: "):
        return f"Found: {detail.removeprefix('findings: ')}"
    blank = "Skipped" if action["result"] == "skip" else "Done"
    return _sentence(detail.replace(" · ", ", ")) or blank


def would_do(summary: str) -> str:
    """The Library's stored decision for a file, as what is going to happen to it."""
    words = [part.partition(" ") for part in _prune(summary)]
    return _sentence(", ".join(f"{_WOULD.get(verb, verb)}{gap}{rest}" for verb, gap, rest in words))


def did(summary: str) -> str:
    return _sentence(", ".join(_prune(summary)))


def outcome(actions: Iterable[Mapping]) -> tuple[str, bool]:
    """``(sentence, failed)`` for one job's audit rows, oldest first.

    A step that failed and later succeeded in the same job is not a failure any more, so only
    each step's last result counts.
    """
    last = {(a["tool"], a["action"]): a for a in actions}
    done: list[str] = []
    for a in last.values():
        if a["result"] == "fail":
            error = (a.get("error") or _detail(a) or "no reason recorded").strip()
            return f"Failed: {error[:160]}", True
        if a["result"] != "ok":
            continue
        if a["tool"] == "mkvprune":
            done += _prune(_detail(a))
        elif a["tool"] == "default-tracks":
            done += _starts(_detail(a))
        elif a["tool"] == "seasonal-shift":
            done += _shift(_detail(a))
        elif a["tool"] == "library":
            done.append(_detail(a).replace(" · ", ", "))
    if not done:
        return NOTHING, False
    return _sentence(", ".join(done)), False
