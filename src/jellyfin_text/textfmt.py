"""The jellyfin-text plain-text playlist format.

Each non-comment line describes one playlist item, prefixed with its type
(case-insensitive; ``song``/``track``/``audio`` alias to ``music``, ``tv``
to ``episode``, and ``film`` to ``movie``)::

    music:   Pink Floyd - Comfortably Numb | The Wall
    episode: Breaking Bad - S02E13 - Phoenix
    movie:   The Matrix (1999)

Blank lines and ``#`` comments are ignored. The ``| Album`` part on music
lines and the ``(Year)`` suffix on movie lines are optional.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class FormatError(Exception):
    """A line could not be parsed. ``line`` is the 1-based line number."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"line {line}: {message}")
        self.line = line


@dataclass(frozen=True)
class MusicEntry:
    artist: str
    title: str
    album: str | None = None

    def render(self) -> str:
        line = f"music: {self.artist} - {self.title}"
        if self.album:
            line += f" | {self.album}"
        return line


@dataclass(frozen=True)
class EpisodeEntry:
    series: str
    season: int
    episode: int
    title: str

    def render(self) -> str:
        return f"episode: {self.series} - S{self.season:02d}E{self.episode:02d} - {self.title}"


@dataclass(frozen=True)
class MovieEntry:
    title: str
    year: int | None = None

    def render(self) -> str:
        if self.year:
            return f"movie: {self.title} ({self.year})"
        return f"movie: {self.title}"


Entry = MusicEntry | EpisodeEntry | MovieEntry

TYPE_ALIASES = {
    "music": "music",
    "song": "music",
    "track": "music",
    "audio": "music",
    "episode": "episode",
    "tv": "episode",
    "movie": "movie",
    "film": "movie",
}

_TYPE_RE = re.compile(r"^([A-Za-z]+)\s*:\s*(.+)$")
_EPISODE_RE = re.compile(
    r"^(?P<series>.+?)\s*-\s*[Ss](?P<season>\d{1,2})[Ee](?P<episode>\d{1,4})"
    r"\s*-\s*(?P<title>.+)$"
)
_MOVIE_YEAR_RE = re.compile(r"^(?P<title>.+?)\s*\((?P<year>\d{4})\)$")


def parse_text(text: str) -> list[Entry]:
    """Parse a playlist file into entries, skipping blanks and # comments."""
    entries: list[Entry] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.append(parse_line(line, lineno))
    return entries


def parse_line(line: str, lineno: int) -> Entry:
    match = _TYPE_RE.match(line)
    if not match:
        raise FormatError(
            lineno,
            "unrecognized line; expected e.g. 'music: Artist - Title', "
            "'episode: Series - S02E13 - Title', or 'movie: Title (Year)'",
        )
    kind = TYPE_ALIASES.get(match.group(1).lower())
    if kind is None:
        raise FormatError(
            lineno,
            f"unknown item type {match.group(1)!r} (expected music, episode, or movie)",
        )
    body = match.group(2).strip()
    if kind == "music":
        return _parse_music(body, lineno)
    if kind == "episode":
        return _parse_episode(body, lineno)
    return _parse_movie(body, lineno)


def _parse_music(body: str, lineno: int) -> MusicEntry:
    album: str | None = None
    if " | " in body:
        body, album_part = body.split(" | ", 1)
        album = album_part.strip() or None
    if " - " not in body:
        raise FormatError(lineno, "music line must look like 'music: Artist - Title'")
    artist, title = body.split(" - ", 1)
    artist, title = artist.strip(), title.strip()
    if not artist or not title:
        raise FormatError(lineno, "music line must look like 'music: Artist - Title'")
    return MusicEntry(artist=artist, title=title, album=album)


def _parse_episode(body: str, lineno: int) -> EpisodeEntry:
    match = _EPISODE_RE.match(body)
    if not match:
        raise FormatError(
            lineno, "episode line must look like 'episode: Series - S02E13 - Title'"
        )
    return EpisodeEntry(
        series=match.group("series").strip(),
        season=int(match.group("season")),
        episode=int(match.group("episode")),
        title=match.group("title").strip(),
    )


def _parse_movie(body: str, lineno: int) -> MovieEntry:
    match = _MOVIE_YEAR_RE.match(body)
    if match:
        return MovieEntry(title=match.group("title").strip(), year=int(match.group("year")))
    return MovieEntry(title=body)


def entry_from_item(item: dict) -> Entry | None:
    """Build the entry a Jellyfin item exports as, or None when it cannot
    be represented in the text format (unsupported type, missing numbers)."""
    name = item.get("Name") or ""
    if not name:
        return None
    item_type = item.get("Type")
    if item_type == "Audio":
        artist = (
            item.get("AlbumArtist")
            or ", ".join(item.get("Artists") or [])
            or "Unknown Artist"
        )
        return MusicEntry(artist=artist, title=name, album=item.get("Album") or None)
    if item_type == "Episode":
        season = item.get("ParentIndexNumber")
        number = item.get("IndexNumber")
        series = item.get("SeriesName") or ""
        if season is None or number is None or not series:
            return None
        return EpisodeEntry(
            series=series, season=int(season), episode=int(number), title=name
        )
    if item_type == "Movie":
        year = item.get("ProductionYear")
        return MovieEntry(title=name, year=int(year) if year else None)
    return None
