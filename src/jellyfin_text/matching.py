"""Match parsed text entries back to Jellyfin items."""

from __future__ import annotations

import difflib
import re
import unicodedata

from .textfmt import EpisodeEntry, MovieEntry, MusicEntry

_SERIES_SEARCH_LIMIT = 30
_MAX_SERIES_CANDIDATES = 6
_EPISODE_SEARCH_LIMIT = 50

_PLACEHOLDER_ARTIST = "unknown artist"


def _norm(value: str | None) -> str:
    """Casefold, drop accents, and collapse whitespace."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.casefold().split())


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _artist_tokens(artist: str) -> list[str]:
    return [token.strip() for token in re.split(r"[,&]", artist) if token.strip()]


def _matches_artist(entry_artist: str, item_artists: list[str]) -> bool:
    """True when any entry artist token plausibly matches the item's artists."""
    artists = [_norm(artist) for artist in item_artists if artist]
    if not artists:
        return False
    joined = " ".join(artists)
    for token in _artist_tokens(entry_artist):
        wanted = _norm(token)
        if not wanted:
            continue
        if wanted in joined:
            return True
        if any(_ratio(wanted, artist) >= 0.8 for artist in artists):
            return True
    return False


class EntryResolver:
    """Resolves text entries to Jellyfin item ids.

    Series lookups and fetched seasons are cached for the resolver's
    lifetime, so importing a long TV playlist costs one search per unique
    series and one request per unique (series, season) instead of two
    requests per line.
    """

    def __init__(self, client) -> None:
        self._client = client
        self._series_candidates: dict[str, list[str]] = {}
        self._seasons: dict[tuple[str, int], list[dict]] = {}

    def resolve(self, entry) -> str | None:
        """Resolve one entry to a Jellyfin item id, or None when nothing
        matches."""
        if isinstance(entry, MusicEntry):
            return self._resolve_music(entry)
        if isinstance(entry, EpisodeEntry):
            return self._resolve_episode(entry)
        if isinstance(entry, MovieEntry):
            return self._resolve_movie(entry)
        return None

    def _resolve_music(self, entry: MusicEntry) -> str | None:
        title = _norm(entry.title)
        artist_is_real = _norm(entry.artist) != _PLACEHOLDER_ARTIST
        best: tuple[int, str] | None = None
        for item in self._client.search(entry.title, "Audio", limit=40):
            name = _norm(item.get("Name"))
            if not name:
                continue
            if name == title:
                score = 4
            elif title in name or name in title:
                score = 3
            elif _ratio(name, title) >= 0.85:
                score = 2
            else:
                continue
            artists = list(item.get("Artists") or [])
            if item.get("AlbumArtist"):
                artists.append(item["AlbumArtist"])
            if artists and artist_is_real:
                if not _matches_artist(entry.artist, artists):
                    continue  # same title, different artist
                score += 2
            if entry.album:
                album = _norm(item.get("Album"))
                wanted = _norm(entry.album)
                if album:
                    if album == wanted:
                        score += 2
                    elif wanted in album or album in wanted:
                        score += 1
            if best is None or score > best[0]:
                best = (score, item.get("Id"))
        if best and best[0] >= 3 and best[1]:
            return best[1]
        return None

    def _resolve_episode(self, entry: EpisodeEntry) -> str | None:
        """Episodes match on series + season + episode number, with the
        title as the final arbiter.

        The primary path pins the series by name, then reads that season.
        The fallback searches episodes by title directly — necessary when
        Jellyfin's search ranks the exact series below a crowd of similarly
        named ones (e.g. "Star Trek" among "Star Trek: <subtitle>" series).
        """
        strict, lenient_series = self._episode_via_series(entry)
        if strict:
            return strict
        strict, lenient_search = self._episode_via_search(entry)
        if strict:
            return strict
        return lenient_search or lenient_series

    def _episode_via_series(
        self, entry: EpisodeEntry
    ) -> tuple[str | None, str | None]:
        """Try each candidate series; returns (strict, lenient).

        strict: right season, right episode number, right title.
        lenient: right season, right title, but a different episode number
        (kept for hand-edited lines whose numbering may be off).
        """
        if entry.series not in self._series_candidates:
            self._series_candidates[entry.series] = _series_candidates(
                self._client, entry.series
            )
        title = _norm(entry.title)
        lenient: str | None = None
        for series_id in self._series_candidates[entry.series]:
            key = (series_id, entry.season)
            if key not in self._seasons:
                self._seasons[key] = self._client.series_episodes(series_id, entry.season)
            for episode in self._seasons[key]:
                if not episode.get("Id") or _norm(episode.get("Name")) != title:
                    continue  # title is the arbiter: never accept a mismatch
                if episode.get("IndexNumber") == entry.episode:
                    return episode["Id"], lenient
                if lenient is None:
                    lenient = episode["Id"]
        return None, lenient

    def _episode_via_search(
        self, entry: EpisodeEntry
    ) -> tuple[str | None, str | None]:
        """Search episodes by title directly; returns (strict, lenient).

        The series name and season must also agree, so the same episode
        title in an unrelated show cannot steal the match.
        """
        title = _norm(entry.title)
        series = _norm(entry.series)
        lenient: str | None = None
        for item in self._client.search(
            entry.title, "Episode", limit=_EPISODE_SEARCH_LIMIT
        ):
            if not item.get("Id") or _norm(item.get("Name")) != title:
                continue
            if _norm(item.get("SeriesName")) != series:
                continue
            if item.get("ParentIndexNumber") != entry.season:
                continue
            if item.get("IndexNumber") == entry.episode:
                return item["Id"], lenient
            if lenient is None:
                lenient = item["Id"]
        return None, lenient

    def _resolve_movie(self, entry: MovieEntry) -> str | None:
        title = _norm(entry.title)
        best: tuple[int, str] | None = None
        for item in self._client.search(entry.title, "Movie", limit=30):
            name = _norm(item.get("Name"))
            if not name:
                continue
            if name == title:
                score = 4
            elif title in name or name in title:
                score = 3
            elif _ratio(name, title) >= 0.9:
                score = 2
            else:
                continue
            if entry.year and item.get("ProductionYear") == entry.year:
                score += 2
            if best is None or score > best[0]:
                best = (score, item.get("Id"))
        if best and best[0] >= 3 and best[1]:
            return best[1]
        return None


def _series_candidates(client, series_name: str) -> list[str]:
    """Series ids to try, best name match first.

    Exact (normalized) name matches come first, then series whose name
    contains the wanted one. Jellyfin's search may rank the exact series
    below dozens of similarly named ones, so several candidates get a
    chance and the episode title decides between them.
    """
    wanted = _norm(series_name)
    exact: list[str] = []
    partial: list[str] = []
    for item in client.search(series_name, "Series", limit=_SERIES_SEARCH_LIMIT):
        item_id = item.get("Id")
        name = _norm(item.get("Name"))
        if not item_id or not name:
            continue
        if name == wanted:
            if item_id not in exact:
                exact.append(item_id)
        elif wanted in name or name in wanted:
            if item_id not in exact and item_id not in partial:
                partial.append(item_id)
    return (exact + partial)[:_MAX_SERIES_CANDIDATES]


def resolve_entry(client, entry) -> str | None:
    """One-shot resolution without caching (simple/test use)."""
    return EntryResolver(client).resolve(entry)
