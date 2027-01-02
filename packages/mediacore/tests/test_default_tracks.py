"""Which tracks a file should start with. Titles and track names are invented."""

from __future__ import annotations

from mediacore.models import PolicyConfig
from mediacore.policy.defaults import KEEP, choose_defaults, describe
from test_policy_rules import mk, probe_of

POLICY = PolicyConfig(default_tracks=True, default_audio_overrides={"Neon Alley": ["eng"]},
                      default_subtitle_honorifics=True)


def audio(i, lang, name="", default=False, codec="ac3", channels=6):
    return mk(i, "audio", codec_id="A_AC3" if codec == "ac3" else "A_OPUS", codec_name=codec,
              language=lang, track_name=name, default=default, channels=channels)


def sub(i, lang, name="", default=False, codec="subrip", forced=False, sdh=False):
    t = mk(i, "subtitle", codec_name=codec, language=lang, track_name=name, default=default)
    t.forced, t.hearing_impaired = forced, sdh
    return t


def choose(*tracks, orig="jpn", title="Some Show", policy=POLICY):
    return choose_defaults(probe_of(mk(0, "video"), *tracks), policy,
                           original_langs={orig} if orig else None, title=title)


def test_a_dubbed_release_starts_in_the_original_with_the_whole_translation() -> None:
    got = choose(audio(1, "eng", default=True), audio(2, "jpn"),
                 sub(3, "eng", "Signs & Songs", default=True), sub(4, "eng", "Dialogue"))
    assert (got.audio, got.subtitle) == (2, 4)


def test_a_title_watched_dubbed_keeps_its_dub_and_gets_the_subtitles_written_for_it() -> None:
    tracks = (audio(1, "jpn", default=True), audio(2, "eng"),
              sub(3, "eng", "English", default=True), sub(4, "eng", "English [Dubtitles]"))
    assert choose(*tracks, title="neon alley") == choose(*tracks, title="Neon Alley")
    got = choose(*tracks, title="Neon Alley")
    assert (got.audio, got.subtitle) == (2, 4)
    assert choose(*tracks).subtitle == 3


def test_subtitles_left_over_from_a_dropped_dub_are_not_the_default() -> None:
    got = choose(audio(1, "eng", default=True), sub(2, "fre", "FR Forced", True, forced=True),
                 sub(3, "eng", "ENG"), orig="eng")
    assert (got.audio, got.subtitle) == (1, 3)


def test_tracks_that_only_look_right_come_last() -> None:
    a = audio(1, "jpn", default=True)
    assert choose(a, sub(2, "eng", "SDH", True, sdh=True), sub(3, "eng")).subtitle == 3
    assert choose(a, sub(2, "eng", "Dub", True), sub(3, "eng", "SDH")).subtitle == 3
    assert choose(a, sub(2, "eng", "Trivia", True), sub(3, "eng")).subtitle == 3
    assert choose(a, sub(2, "eng", "For non-English dialogue", True), sub(3, "eng")).subtitle == 3
    assert choose(a, sub(2, "eng", "PGS", True, "hdmv_pgs_subtitle"), sub(3, "eng")).subtitle == 3
    assert choose(a, sub(2, "eng", "SDH")).subtitle == 2  # nothing better
    assert choose(audio(1, "jpn", "Commentary", True), audio(2, "jpn")).audio == KEEP
    assert choose(audio(1, "jpn", "Commentary", True), audio(2, "jpn"), sub(3, "eng")).audio == 2


def test_honorifics_win_only_when_asked_for() -> None:
    tracks = (audio(1, "jpn"), sub(2, "eng", "Without Honorifics", True),
              sub(3, "eng", "Honorifics"))
    assert choose(*tracks).subtitle == 3
    assert choose(audio(1, "jpn"), sub(2, "eng", default=True), sub(3, "enm")).subtitle == 3
    plain = POLICY.model_copy(update={"default_subtitle_honorifics": False})
    assert choose(*tracks, policy=plain).subtitle == 2


def test_a_single_subtitle_flagged_forced_is_still_the_whole_translation() -> None:
    assert choose(audio(1, "jpn"), sub(2, "eng", "English", True, forced=True),
                  sub(3, "ara")).subtitle == 2
    assert choose(audio(1, "jpn"), sub(2, "eng", "English", True, forced=True),
                  sub(3, "eng", "English [Dub]"), sub(4, "eng", "English [Forced]")).subtitle == 2
    assert choose(audio(1, "jpn"), sub(2, "eng", default=True, forced=True),
                  sub(3, "eng")).subtitle == 3


def test_other_languages_stand_in_only_for_a_foreign_title() -> None:
    assert choose(audio(1, "jpn"), sub(2, "fre", default=True), sub(3, "ara")).subtitle == 3
    assert choose(audio(1, "eng"), sub(2, "fre", default=True), sub(3, "ara"),
                  orig="eng").subtitle is None
    assert choose(audio(1, "eng"), sub(2, "eng", "Forced", forced=True), orig="eng").subtitle == 2


def test_a_dub_is_kept_when_there_is_nothing_to_read() -> None:
    got = choose(audio(1, "eng", default=True), audio(2, "jpn"), sub(3, "eng", "Signs", True))
    assert (got.audio, got.subtitle) == (KEEP, KEEP)


def test_an_unknown_original_leaves_the_audio_alone() -> None:
    assert choose(audio(1, "eng", default=True), audio(2, "jpn"), sub(3, "eng"), orig=None).audio == KEEP
    assert choose(audio(1, "und", default=True), sub(3, "eng")).audio == KEEP


def test_the_copy_for_limited_players_stands_in_for_its_source() -> None:
    got = choose(audio(1, "jpn", codec="opus", channels=8, default=True),
                 audio(2, "jpn", "Surround [5.1 AC-3 compat]"), sub(3, "eng"))
    assert got.audio == 2


def test_only_wrong_flags_are_changed() -> None:
    pr = probe_of(mk(0, "video"), audio(1, "eng", default=True), audio(2, "jpn"),
                  sub(3, "eng", default=True), sub(4, "fre", default=True))
    got = choose_defaults(pr, POLICY, original_langs={"jpn"}).changes(pr)
    assert got == {1: False, 2: True, 4: False}
    assert describe(got, pr) == "start with jpn audio; start with eng subtitles"
    # no default at all: the first audio track starts anyway, a subtitle does not
    pr = probe_of(mk(0, "video"), audio(1, "jpn"), audio(2, "eng"), sub(3, "eng"))
    assert choose_defaults(pr, POLICY, original_langs={"jpn"}).changes(pr) == {3: True}
