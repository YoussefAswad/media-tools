"""Shared configuration models.

The unified config is composed of small, tool-agnostic sections. Secrets are kept out of
the file itself: any string may reference an environment variable as ``${VAR}`` or
``${VAR:-default}`` and is expanded at load time (see :mod:`mediacore.config`). This keeps
``config.yaml`` safe to edit in the web UI — the file holds env *references*, not secrets.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# Canonical policy defaults, mirroring the original arr-quality-check.sh knobs.
DEFAULT_AUDIO_ALLOW: set[str] = {"ac3", "eac3", "truehd", "mlp", "dts"}
DEFAULT_SUBTITLE_KEEP_LANGS: set[str] = {"eng", "en", "ara", "ar"}
#: ffprobe codec names for bitmap subtitle formats (the ones a TV player tends to choke on).
DEFAULT_SUBTITLE_IMAGE_CODECS: set[str] = {
    "hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "hdmv_text_subtitle",
}


class ArrInstance(BaseModel):
    """A Radarr or Sonarr instance plus optional local↔remote path translation.

    ``media_root`` is the library path prefix as the *arr* reports it (in the webhook
    payload / its own DB); ``local_media_root`` is where this container mounts the same
    library. When both are set, paths are translated in each direction (see
    :mod:`mediacore.paths`). Leave both unset when the mounts are identical.
    """

    base_url: str
    api_key: str
    media_root: Path | None = None
    local_media_root: Path | None = None

    @model_validator(mode="after")
    def _both_or_neither(self) -> ArrInstance:
        if (self.media_root is None) != (self.local_media_root is None):
            raise ValueError("media_root and local_media_root must both be set or both omitted")
        return self


class ArrConfig(BaseModel):
    radarr: ArrInstance | None = None
    sonarr: ArrInstance | None = None


class NtfyConfig(BaseModel):
    url: str = "http://ntfy:80"
    topic: str = "media-quality"
    #: When set, per-action status notifications go here instead of ``topic``.
    status_topic: str | None = None
    user: str | None = None
    password: str | None = None
    #: ``job`` = one rollup per file; ``action`` = one per step; ``off`` = only failures.
    status_granularity: Literal["job", "action", "off"] = "job"

    def status_topic_resolved(self) -> str:
        return self.status_topic or self.topic


class PolicyConfig(BaseModel):
    """Quality-check + pruning policy (shared by quality-check and the prune step)."""

    audio_allow: set[str] = set(DEFAULT_AUDIO_ALLOW)
    audio_min_channels: int = 2
    audio_max_tracks: int = 2

    # --- audio language filter ---------------------------------------------------------
    # Off by default: unlike the subtitle rules, getting this wrong removes audio, so it has to
    # be a deliberate choice rather than something an upgrade switches on.
    #: Drop audio tracks whose language is neither wanted nor original.
    audio_language_filter: bool = False
    #: Languages always kept, on top of the original language (ISO-639-2 or IETF).
    audio_keep_langs: set[str] = {"eng", "ara"}
    #: Also keep the title's original language, from the arr's ``originalLanguage``. When it can't
    #: be resolved (arr unreachable, title not in the arr, placeholder value) the filter keeps
    #: every track rather than guessing.
    audio_keep_original: bool = True
    #: Never drop an untagged track (``und``/``mis``/``zxx``): its language is unknown, which is
    #: not the same as unwanted. Measured on a real library, 0.5% of files have one and dropping
    #: it would have left them silent.
    audio_keep_untagged: bool = True
    #: Per-title original-language overrides, keyed by the arr title, for the cases where the
    #: metadata's "production origin" isn't the audio you want — e.g. ``Star Wars: Visions`` is
    #: an English-original Lucasfilm production whose Japanese track is the authentic one.
    audio_original_overrides: dict[str, list[str]] = Field(default_factory=dict)
    subtitle_keep_langs: set[str] = set(DEFAULT_SUBTITLE_KEEP_LANGS)
    #: Which foreign-language subtitles to drop. ``all`` drops every codec; ``image`` drops only
    #: bitmap subs (PGS/VobSub) and leaves foreign SRT/ASS in place — the right scope when the
    #: motivation is a player that chokes on many image subs rather than saving space, since
    #: text subs cost ~200 KB a file and image subs run to megabytes each.
    subtitle_drop_scope: Literal["all", "image"] = "all"
    #: ffprobe codec names counted as image-based subtitles for ``subtitle_drop_scope: image``.
    subtitle_image_codecs: set[str] = set(DEFAULT_SUBTITLE_IMAGE_CODECS)
    #: Whether an untagged/``und`` subtitle counts as foreign (default: keep it).
    subtitle_flag_untagged: bool = False
    #: Guard: never drop the subtitle currently flagged default, even if foreign.
    keep_default_subtitle: bool = False
    #: Remux mp4-family containers (.mp4/.m4v/.mov) to MKV even when nothing else needs pruning,
    #: so the library stays pure-MKV. The usual subtitle/audio policies still apply on top.
    remux_to_mkv: bool = False

    # --- which tracks a file starts with -----------------------------------------------
    #: Set the default audio and subtitle of every new file, instead of keeping the release's own
    #: choice: the original language (an ``audio_original_overrides`` entry counts as one), with
    #: the full subtitle in the first of ``default_subtitle_langs``. Only flags change.
    default_tracks: bool = False
    #: Titles to start in another language than the original, e.g. a show you watch dubbed:
    #: ``{"Some Anime": [eng]}``.
    default_audio_overrides: dict[str, list[str]] = Field(default_factory=dict)
    #: Languages for the default subtitle, best first. Signs-only, commentary, hearing-impaired
    #: and dub-only subtitles are used only when there is nothing better.
    default_subtitle_langs: list[str] = Field(default_factory=lambda: ["eng", "ara"])
    #: Of two full subtitles, prefer the one that keeps honorifics (-san, -senpai).
    default_subtitle_honorifics: bool = False


class QbitConfig(BaseModel):
    """qBittorrent WebUI connection, used to snapshot per-download bandwidth at import."""

    base_url: str = "http://qbittorrent:45666"
    username: str = ""
    password: str = ""


class JellyfinConfig(BaseModel):
    """Jellyfin connection, used to refresh a file's metadata after the pipeline changes it."""

    base_url: str = "http://jellyfin:8096"
    api_key: str = ""
    #: Local path prefix -> the prefix Jellyfin mounts the same media at, when they differ
    #: (e.g. ``{"/data/Shows": "/data/tvshows"}``). Only needed to make the exact-path match work;
    #: without it the client still falls back to matching on the trailing path components.
    path_map: dict[str, str] = Field(default_factory=dict)
    #: How many trailing path components must match for the fallback lookup to accept an item.
    #: A match is only used when exactly one library item matches, so a title present in two
    #: libraries is left to the library scan rather than refreshed by guess.
    path_suffix_parts: int = 3


class TmdbConfig(BaseModel):
    """TMDb access, so that an episode gets the number Jellyfin will look up."""

    #: Either kind of key from themoviedb.org, Settings, API. Empty = no check.
    api_key: str = ""
    #: Name new episodes by TMDb's numbers and show those numbers everywhere. Off = only say so
    #: when a file has another number.
    renumber: bool = False


class AuditConfig(BaseModel):
    #: Root for the SQLite db, JSONL audit files, and seasonal-shift undo files.
    state_dir: Path = Path("/state")


class WebConfig(BaseModel):
    #: The login page's user name and password. With either one empty there is no login. (The
    #: names are from when this was HTTP basic auth.)
    basic_auth_user: str | None = None
    basic_auth_password: str | None = None
    #: first day of the week in the calendar.
    week_start: Literal["saturday", "sunday", "monday"] = "monday"
    #: where these pages are opened, such as https://media.example.com. A notification then opens
    #: the page it is about. Unset = it opens nothing.
    address: str | None = None
    #: show the pages from before the new app, at the same addresses.
    classic: bool = False

    @field_validator("address")
    @classmethod
    def _web_address(cls, v: str | None) -> str | None:
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("address must start with http:// or https://")
        return v.rstrip("/") if v else None


class CoreConfig(BaseModel):
    """The shared config sections. Tools extend this (e.g. the orchestrator adds shows)."""

    arr: ArrConfig = ArrConfig()
    ntfy: NtfyConfig = NtfyConfig()
    policy: PolicyConfig = PolicyConfig()
    audit: AuditConfig = AuditConfig()
    web: WebConfig = WebConfig()
    #: qBittorrent connection for the download bandwidth ledger (None = ledger capture disabled).
    qbit: QbitConfig | None = None
    #: Jellyfin connection for post-import library refresh (None = refresh disabled).
    jellyfin: JellyfinConfig | None = None
    #: TMDb access for the episode number check (None = no check).
    tmdb: TmdbConfig | None = None
    #: Shared secret ARR must send (custom header) for webhook requests to be accepted.
    webhook_secret: str | None = None
