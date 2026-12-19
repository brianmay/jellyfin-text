import unittest

from jellyfin_text.matching import EntryResolver, resolve_entry
from jellyfin_text.textfmt import EpisodeEntry, MovieEntry, MusicEntry


class FakeClient:
    """Duck-typed stand-in for JellyfinClient with canned search results."""

    def __init__(self, audio=(), series=(), movies=(), episodes=(),
                 episode_search=(), series_episodes_map=None):
        self.audio = list(audio)
        self.series = list(series)
        self.movies = list(movies)
        self.episodes = list(episodes)
        self.episode_search = list(episode_search)
        self.series_episodes_map = series_episodes_map or {}
        self.episode_fetches = 0

    def search(self, term, item_types, limit=40):
        if item_types == "Audio":
            return self.audio
        if item_types == "Series":
            return self.series
        if item_types == "Movie":
            return self.movies
        if item_types == "Episode":
            return self.episode_search
        return []

    def series_episodes(self, series_id, season):
        self.episode_fetches += 1
        return self.series_episodes_map.get(series_id, self.episodes)


class MusicMatching(unittest.TestCase):
    def test_prefers_matching_artist(self):
        client = FakeClient(
            audio=[
                {"Id": "1", "Name": "Hurt", "Artists": ["Johnny Cash"], "Album": "American IV"},
                {
                    "Id": "2",
                    "Name": "Hurt",
                    "Artists": ["Nine Inch Nails"],
                    "Album": "The Downward Spiral",
                },
            ]
        )
        entry = MusicEntry("Nine Inch Nails", "Hurt")
        self.assertEqual(resolve_entry(client, entry), "2")

    def test_rejects_wrong_artist(self):
        client = FakeClient(audio=[{"Id": "1", "Name": "Hurt", "Artists": ["Johnny Cash"]}])
        self.assertIsNone(resolve_entry(client, MusicEntry("Nine Inch Nails", "Hurt")))

    def test_album_breaks_ties(self):
        client = FakeClient(
            audio=[
                {
                    "Id": "1",
                    "Name": "Closer",
                    "Artists": ["Nine Inch Nails"],
                    "Album": "Single",
                },
                {
                    "Id": "2",
                    "Name": "Closer",
                    "Artists": ["Nine Inch Nails"],
                    "Album": "The Downward Spiral",
                },
            ]
        )
        entry = MusicEntry("Nine Inch Nails", "Closer", "The Downward Spiral")
        self.assertEqual(resolve_entry(client, entry), "2")

    def test_no_title_match(self):
        client = FakeClient(audio=[{"Id": "1", "Name": "Something Else", "Artists": ["X"]}])
        self.assertIsNone(resolve_entry(client, MusicEntry("X", "Hurt")))

    def test_placeholder_artist_is_not_required(self):
        client = FakeClient(audio=[{"Id": "1", "Name": "Clair de Lune"}])
        entry = MusicEntry("Unknown Artist", "Clair de Lune")
        self.assertEqual(resolve_entry(client, entry), "1")


class EpisodeMatching(unittest.TestCase):
    def test_matches_series_season_episode(self):
        client = FakeClient(
            series=[{"Id": "s1", "Name": "Breaking Bad"}],
            episodes=[
                {"Id": "e1", "IndexNumber": 1, "Name": "Seven Thirty-Seven"},
                {"Id": "e2", "IndexNumber": 2, "Name": "Over"},
            ],
        )
        entry = EpisodeEntry("Breaking Bad", 2, 2, "Over")
        self.assertEqual(resolve_entry(client, entry), "e2")

    def test_series_not_found(self):
        client = FakeClient()
        self.assertIsNone(resolve_entry(client, EpisodeEntry("Firefly", 1, 1, "Serenity")))

    def test_episode_number_missing(self):
        client = FakeClient(
            series=[{"Id": "s1", "Name": "Breaking Bad"}],
            episodes=[{"Id": "e1", "IndexNumber": 1, "Name": "Seven Thirty-Seven"}],
        )
        self.assertIsNone(resolve_entry(client, EpisodeEntry("Breaking Bad", 2, 13, "Phoenix")))

    def test_series_and_season_are_cached_across_resolves(self):
        client = FakeClient(
            series=[{"Id": "s1", "Name": "Breaking Bad"}],
            episodes=[
                {"Id": "e1", "IndexNumber": 1, "Name": "Seven Thirty-Seven"},
                {"Id": "e2", "IndexNumber": 2, "Name": "Over"},
            ],
        )
        resolver = EntryResolver(client)
        self.assertEqual(resolver.resolve(EpisodeEntry("Breaking Bad", 2, 2, "Over")), "e2")
        self.assertEqual(
            resolver.resolve(EpisodeEntry("Breaking Bad", 2, 1, "Seven Thirty-Seven")), "e1"
        )
        self.assertEqual(client.episode_fetches, 1)


class EpisodeDisambiguation(unittest.TestCase):
    """Regression tests for the multi-series "Star Trek" field bug: the
    exact series is missing from (or buried in) series search results, and
    lookalike series must not steal or veto the match."""

    def test_search_fallback_rescues_hidden_series(self):
        # The exact "Star Trek" series is absent from series search results;
        # lookalikes have no matching title; the episode search finds it.
        client = FakeClient(
            series=[
                {"Id": "sk", "Name": "Star Trek: Short Treks"},
                {"Id": "sd", "Name": "Star Trek: Discovery"},
            ],
            series_episodes_map={
                "sk": [{"Id": "x1", "IndexNumber": 2, "Name": "Runaway"}],
                "sd": [{"Id": "y1", "IndexNumber": 17, "Name": "The Wolf Inside"}],
            },
            episode_search=[
                {
                    "Id": "tos17",
                    "Name": "The Squire of Gothos",
                    "SeriesName": "Star Trek",
                    "ParentIndexNumber": 1,
                    "IndexNumber": 17,
                }
            ],
        )
        entry = EpisodeEntry("Star Trek", 1, 17, "The Squire of Gothos")
        self.assertEqual(resolve_entry(client, entry), "tos17")

    def test_number_match_with_wrong_title_is_rejected(self):
        # A lookalike series has S01E17, but the title does not agree: no
        # silent wrong match, and nothing else to rescue the line.
        client = FakeClient(
            series=[{"Id": "sd", "Name": "Star Trek: Discovery"}],
            series_episodes_map={
                "sd": [{"Id": "y1", "IndexNumber": 17, "Name": "The Wolf Inside"}]
            },
        )
        entry = EpisodeEntry("Star Trek", 1, 17, "The Squire of Gothos")
        self.assertIsNone(resolve_entry(client, entry))

    def test_exact_series_is_preferred_over_lookalikes(self):
        # The lookalike sorts first in search results AND has an episode 17;
        # the exact series must win because the title only agrees there.
        client = FakeClient(
            series=[
                {"Id": "sd", "Name": "Star Trek: Discovery"},
                {"Id": "tos", "Name": "Star Trek"},
            ],
            series_episodes_map={
                "sd": [{"Id": "y1", "IndexNumber": 17, "Name": "The Wolf Inside"}],
                "tos": [
                    {"Id": "tos17", "IndexNumber": 17, "Name": "The Squire of Gothos"}
                ],
            },
        )
        entry = EpisodeEntry("Star Trek", 1, 17, "The Squire of Gothos")
        self.assertEqual(resolve_entry(client, entry), "tos17")

    def test_wrong_number_but_right_title_still_matches(self):
        # Hand-edited line with off-by-one numbering: series, season, and
        # title agree, so the episode is accepted despite the wrong number.
        client = FakeClient(
            series=[{"Id": "s1", "Name": "Breaking Bad"}],
            episodes=[{"Id": "e2", "IndexNumber": 2, "Name": "Over"}],
        )
        entry = EpisodeEntry("Breaking Bad", 2, 99, "Over")
        self.assertEqual(resolve_entry(client, entry), "e2")


class MovieMatching(unittest.TestCase):
    def test_year_wins(self):
        client = FakeClient(
            movies=[
                {"Id": "m1", "Name": "Dune", "ProductionYear": 2021},
                {"Id": "m2", "Name": "Dune", "ProductionYear": 1984},
            ]
        )
        self.assertEqual(resolve_entry(client, MovieEntry("Dune", 1984)), "m2")
        self.assertEqual(resolve_entry(client, MovieEntry("Dune", 2021)), "m1")

    def test_yearless_takes_name_match(self):
        client = FakeClient(movies=[{"Id": "m1", "Name": "Dune", "ProductionYear": 1984}])
        self.assertEqual(resolve_entry(client, MovieEntry("Dune", None)), "m1")

    def test_no_name_match(self):
        client = FakeClient(movies=[{"Id": "m1", "Name": "Arrival"}])
        self.assertIsNone(resolve_entry(client, MovieEntry("Dune", None)))


if __name__ == "__main__":
    unittest.main()
