from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path

from mediacore.renumber.models import FileOperation, ShowConfig

#: The only filename shape this understands: ``Show - S01E02[ - Title].ext``.
#: Two-digit season/episode only — multi-episode files (``S01E01-E02``) and >99-episode seasons
#: do not match and are skipped rather than mis-numbered.
EPISODE_PATTERN = re.compile(r"(.+) - [Ss](\d{2})[Ee](\d{2})( - .*)?\.(.+)")


def destination(folder: Path, match: re.Match[str], season: int, episode: int) -> Path:
    """Where the matched file belongs in the show's ``folder`` under another number."""
    show_name, _, _, title, ext = match.groups()
    # the title group is " - <title>"; drop only that separator, a title can start with a dash
    title = title.removeprefix(" - ").strip() if title else ""
    name = f"{show_name} - S{season:02d}E{episode:02d}{f' - {title}' if title else ''}.{ext}"
    return folder / ("Specials" if season == 0 else f"Season {season}") / name


def plan_operations(
    show: ShowConfig,
    scanner: Callable[[Path], Iterable[tuple[Path, re.Match[str]]]],
) -> list[FileOperation]:

    operations: list[FileOperation] = []

    for file, match in scanner(show.path):

        season_int, episode_int = int(match[2]), int(match[3])

        if season_int == 0:
            if episode_int not in show.specials:
                continue
            new_season: int = 0
            new_episode: int = show.specials[episode_int]
        elif season_int not in show.seasons:
            continue
        else:
            config = show.seasons[season_int]
            new_season = season_int + config.season_offset
            new_episode = episode_int + config.episode_offset
            if new_episode < 1:
                continue

        operations.append(
            FileOperation(
                source=file,
                destination=destination(show.path, match, new_season, new_episode),
                season=season_int,
                episode=episode_int,
            )
        )

    return operations
