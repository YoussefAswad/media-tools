"""Two files of one show under the same episode number.

Jellyfin goes by the number in the file name and shows such a pair as two versions of one episode,
so the new one looks like it never arrived. It happens with specials: Sonarr numbers them like
TVDB, while the files here may follow TMDb.
"""

from __future__ import annotations

import re
from pathlib import Path

_VIDEO = {".mkv", ".mp4", ".m4v", ".avi", ".ts"}
#: S01E02, S01E02E03, S01E02-E03 and S01E02-03. Not the 1080 in "S01E02-1080p".
_NUMBER = re.compile(r"\bS(\d{1,2})[ ._]?E(\d{1,3})((?:-?E\d{1,3}|-\d{1,3})*)(?![\dp])", re.IGNORECASE)
_SEASON_FOLDER = re.compile(r"(?:season|series) ?\d+|specials?|s\d{1,2}", re.IGNORECASE)


def episodes(name: str) -> set[tuple[int, int]]:
    """Every (season, episode) a file name claims; a range counts in full."""
    m = _NUMBER.search(name)
    if not m:
        return set()
    season, numbers = int(m[1]), [int(m[2]), *map(int, re.findall(r"\d+", m[3]))]
    return {(season, n) for n in range(min(numbers), max(numbers) + 1)}


def clashes(path: str | Path) -> list[Path]:
    """The show's other video files that claim an episode ``path`` claims too."""
    path = Path(path)
    mine = episodes(path.name)
    if not mine:
        return []
    folder = path.parent
    show = folder.parent if _SEASON_FOLDER.fullmatch(folder.name) else folder
    return sorted(
        other
        for other in show.rglob("*")
        if other.suffix.lower() in _VIDEO
        and not other.name.endswith(".tmp.mkv")  # a prune that was cut off
        and other != path
        and mine & episodes(other.name)
    )
