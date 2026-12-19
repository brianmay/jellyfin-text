import unittest

from jellyfin_text.textfmt import (
    EpisodeEntry,
    FormatError,
    MovieEntry,
    MusicEntry,
    entry_from_item,
    parse_text,
)


class ParseTest(unittest.TestCase):
    def test_music_with_album(self):
        (entry,) = parse_text("music: Pink Floyd - Comfortably Numb | The Wall")
        self.assertEqual(entry, MusicEntry("Pink Floyd", "Comfortably Numb", "The Wall"))

    def test_music_without_album(self):
        (entry,) = parse_text("song: Nirvana - Smells Like Teen Spirit")
        self.assertEqual(entry, MusicEntry("Nirvana", "Smells Like Teen Spirit"))

    def test_aliases_and_case_insensitivity(self):
        a, b, c = parse_text(
            "TV: Firefly - S01E01 - Serenity\n"
            "FILM: Alien (1979)\n"
            "AUDIO: Daft Punk - One More Time"
        )
        self.assertEqual(a, EpisodeEntry("Firefly", 1, 1, "Serenity"))
        self.assertEqual(b, MovieEntry("Alien", 1979))
        self.assertEqual(c, MusicEntry("Daft Punk", "One More Time"))

    def test_comments_and_blank_lines(self):
        (entry,) = parse_text("# jellyfin-text v1\n\n   \n# a comment\nmusic: A - B\n")
        self.assertEqual(entry, MusicEntry("A", "B"))

    def test_movie_without_year(self):
        (entry,) = parse_text("movie: Arrival")
        self.assertEqual(entry, MovieEntry("Arrival", None))

    def test_music_needs_separator(self):
        with self.assertRaises(FormatError):
            parse_text("music: Comfortably Numb")

    def test_unknown_type(self):
        with self.assertRaises(FormatError):
            parse_text("book: Dune")

    def test_untyped_line(self):
        with self.assertRaises(FormatError):
            parse_text("Breaking Bad - S01E01 - Pilot")

    def test_error_mentions_line_number(self):
        with self.assertRaises(FormatError) as ctx:
            parse_text("music: A - B\nmusic: no separator here")
        self.assertEqual(ctx.exception.line, 2)

    def test_roundtrip_render(self):
        entries = [
            MusicEntry("Pink Floyd", "Comfortably Numb", "The Wall"),
            EpisodeEntry("Breaking Bad", 2, 13, "Phoenix"),
            MovieEntry("The Matrix", 1999),
        ]
        text = "\n".join(entry.render() for entry in entries)
        self.assertEqual(parse_text(text), entries)


class ItemToEntryTest(unittest.TestCase):
    def test_audio(self):
        item = {
            "Type": "Audio",
            "Name": "Us and Them",
            "Artists": ["Pink Floyd"],
            "Album": "The Dark Side of the Moon",
        }
        self.assertEqual(
            entry_from_item(item),
            MusicEntry("Pink Floyd", "Us and Them", "The Dark Side of the Moon"),
        )

    def test_audio_prefers_album_artist(self):
        item = {
            "Type": "Audio",
            "Name": "Us and Them",
            "Artists": ["David Gilmour", "Rick Wright"],
            "AlbumArtist": "Pink Floyd",
            "Album": "The Dark Side of the Moon",
        }
        self.assertEqual(entry_from_item(item).artist, "Pink Floyd")

    def test_episode(self):
        item = {
            "Type": "Episode",
            "Name": "Phoenix",
            "SeriesName": "Breaking Bad",
            "ParentIndexNumber": 2,
            "IndexNumber": 13,
        }
        self.assertEqual(entry_from_item(item), EpisodeEntry("Breaking Bad", 2, 13, "Phoenix"))

    def test_movie(self):
        item = {"Type": "Movie", "Name": "The Matrix", "ProductionYear": 1999}
        self.assertEqual(entry_from_item(item), MovieEntry("The Matrix", 1999))

    def test_unsupported_type(self):
        self.assertIsNone(entry_from_item({"Type": "MusicVideo", "Name": "Whatever"}))

    def test_episode_missing_numbers(self):
        self.assertIsNone(
            entry_from_item({"Type": "Episode", "Name": "Special", "SeriesName": "X"})
        )


if __name__ == "__main__":
    unittest.main()
