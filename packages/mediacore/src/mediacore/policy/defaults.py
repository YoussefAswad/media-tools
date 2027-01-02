"""Which audio and subtitle track a file should start with.

mkvprune decides what a file *keeps*, and carries the release's own default flags over. Releases
set those for their own audience: an anime starts in the English dub with only signs translated,
a French release starts with the lines meant for its French dub. This module picks instead:

* audio in the title's original language, unless the title is listed in ``default_audio_overrides``;
* the full subtitle in the first wanted language, never a partial one while a full one exists.

It only ever moves flags. "No opinion" (:data:`KEEP`) is the answer whenever the file does not say
enough to be sure, because a wrong default is worse than the release's own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from mkvprune.classify import lang_key, needs_compat_downmix
from mkvprune.mux import is_compat_track

from mediacore.models import PolicyConfig
from mediacore.probe import ProbeResult, Track, lang_in, names_no_language

#: Leave this kind of track's flags exactly as they are.
KEEP: Final = "keep"

# What a track is for is only ever written in its name; the flags are often missing.
_COMMENTARY = re.compile(r"comment|trivia", re.I)
_SIGNS = re.compile(r"\b(signs?|sings|songs?|s\s*&\s*s|lyrics|karaoke)\b", re.I)
_PARTIAL = re.compile(r"\bforced\b|foreign (parts|dialog)|non-english|on-screen", re.I)
_FULL = re.compile(r"\bfull\b|dialog", re.I)
_DUB = re.compile(r"\bdub\b|\bdub\s*titles?\b|for english audio", re.I)
_HEARING = re.compile(r"\bsdh\b|\bcc\b|hearing", re.I)
_HONORIFICS = re.compile(r"honorific", re.I)
_NO_HONORIFICS = re.compile(r"(\bno|\bnon|without)[\s-]+honorific", re.I)
_PICTURES = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}
#: "English with honorifics", as some groups tag it so that players can tell the two apart.
_ENGLISH = {"eng", "en", "enm"}


@dataclass(frozen=True)
class Defaults:
    """The wanted default of each kind: a track id, None for "no default", or :data:`KEEP`."""

    audio: int | str | None = KEEP
    subtitle: int | str | None = KEEP

    def changes(self, probe: ProbeResult) -> dict[int, bool]:
        """Track id -> the flag it should get, for the tracks whose flag is wrong now."""
        out: dict[int, bool] = {}
        for want, tracks in ((self.audio, probe.audio), (self.subtitle, probe.subtitles)):
            if want == KEEP or not tracks:
                continue
            first = tracks[0]
            if first.kind == "audio" and first.mkv_id == want and not any(
                    t.default for t in tracks):
                continue  # with no default to go by, players start the first audio track anyway
            out |= {t.mkv_id: t.mkv_id == want for t in tracks if t.default != (t.mkv_id == want)}
        return out


def _codes(langs: list[str]) -> set[str]:
    low = {c.lower() for c in langs}
    return low | _ENGLISH if low & _ENGLISH else low


def _is_commentary(t: Track) -> bool:
    return t.commentary or bool(_COMMENTARY.search(t.track_name))


def is_partial(t: Track, subtitles: list[Track]) -> bool:
    """Whether ``t`` only covers part of the dialogue: signs and songs, or the foreign lines."""
    if _PARTIAL.search(t.track_name):
        return True
    if _FULL.search(t.track_name):
        return False
    if _SIGNS.search(t.track_name):
        return True
    # The flag alone is not enough: releases often set it on a full one, when it is the only
    # subtitle or sits beside one that says it is the partial one.
    others = [o for o in subtitles if o is not t and o.language == t.language]
    return t.forced and any(not o.forced for o in others) and not any(
        _PARTIAL.search(o.track_name) or _SIGNS.search(o.track_name) for o in others
    )


def _pick_audio(probe: ProbeResult, langs: set[str]) -> Track | None:
    found = [t for t in probe.audio if lang_in(t, langs) and not _is_commentary(t)]
    if not found:
        return None
    sources = [t for t in found if not is_compat_track(t)] or found
    chosen = next((t for t in found if t.default), sources[0])
    if needs_compat_downmix(chosen):  # the copy limited players can decode stands in for it
        return next((t for t in found if is_compat_track(t) and lang_key(t) == lang_key(chosen)),
                    chosen)
    return chosen


def _pick_subtitle(
    probe: ProbeResult, lang: str, *, dubbed: bool, honorifics: bool
) -> Track | None:
    full = [
        t for t in probe.subtitles
        if lang_in(t, _codes([lang])) and not _is_commentary(t)
        and not is_partial(t, probe.subtitles)
    ]

    def rank(t: Track) -> tuple:
        name = t.track_name
        polite = (t.language == "enm" or bool(_HONORIFICS.search(name))) and not (
            _NO_HONORIFICS.search(name))
        return (
            bool(_DUB.search(name)) != dubbed,
            t.hearing_impaired or bool(_HEARING.search(name)),
            honorifics and not dubbed and not polite,
            t.codec_name in _PICTURES,
            not t.default,
            t.mkv_id,
        )

    return min(full, key=rank, default=None)


def choose_defaults(
    probe: ProbeResult,
    policy: PolicyConfig,
    *,
    original_langs: set[str] | None,
    title: str | None = None,
) -> Defaults:
    """The tracks this file should start with. ``original_langs`` None means "not known"."""
    wanted = next((v for k, v in policy.default_audio_overrides.items()
                   if title and k.strip().lower() == title.strip().lower()), None)
    langs = _codes(wanted) if wanted else set(original_langs or ())
    native = _codes(sorted(original_langs or ()))
    audio = _pick_audio(probe, langs) if langs else None
    playing = audio or next((t for t in probe.audio if t.default), None) or next(
        iter(probe.audio), None)
    english_title = bool(native & _ENGLISH)
    dubbed = bool(original_langs) and not english_title and playing is not None and (
        lang_in(playing, _ENGLISH))

    subtitle: int | str | None = KEEP
    for i, lang in enumerate(policy.default_subtitle_langs):
        if i and english_title:
            break  # the other languages stand in for a translation an English title doesn't need
        pick = _pick_subtitle(probe, lang, dubbed=dubbed,
                              honorifics=policy.default_subtitle_honorifics)
        if pick:
            subtitle = pick.mkv_id
            break

    if subtitle == KEEP and english_title and probe.subtitles:
        lines = [t for t in probe.subtitles if lang_in(t, _ENGLISH)
                 and is_partial(t, probe.subtitles) and not _is_commentary(t)]
        subtitle = next((t.mkv_id for t in lines if t.default), lines[0].mkv_id if lines else None)
        if not lines and any(t.default and names_no_language(t.language) for t in probe.subtitles):
            subtitle = KEEP  # may well be the English one

    # Turning a dub off without a translation to read would leave the film unwatchable.
    understood = audio is not None and lang_in(audio, _codes(policy.default_subtitle_langs))
    if audio is not None and subtitle == KEEP and not understood and not wanted:
        audio = None
    return Defaults(audio=audio.mkv_id if audio else KEEP, subtitle=subtitle)


def describe(changes: dict[int, bool], probe: ProbeResult) -> str:
    """``start with jpn audio; start with eng subtitles``."""
    by_id = {t.mkv_id: t for t in probe.tracks}
    parts = []
    for kind, noun in (("audio", "audio"), ("subtitle", "subtitles")):
        ids = [i for i in changes if by_id[i].kind == kind]
        if not ids:
            continue
        now = [t for t in by_id.values()
               if t.kind == kind and changes.get(t.mkv_id, t.default)]
        parts.append(f"start with {now[0].language} {noun}" if now else f"start with no {noun}")
    return "; ".join(parts)
