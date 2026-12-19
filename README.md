# jellyfin-text

Round-trip [Jellyfin](https://jellyfin.org) playlists through plain text.
Export a playlist to a `.txt` file, edit it in any editor, and import it
back: the playlist is replaced to match the file exactly.

## Usage

```sh
jellyfin-text list                                  # playlists with ids and item counts
jellyfin-text export 'Chill Mix'                   # writes "Chill Mix.txt"
jellyfin-text export 'Chill Mix' -o -               # print to stdout instead
jellyfin-text import 'Chill Mix.txt'               # target from the '# playlist:' header
jellyfin-text import my-edits.txt 'Chill Mix'      # ...or named explicitly
jellyfin-text import my-edits.txt 'Road Trip' --create
```

Between export and import, edit the file however you like: reorder lines,
delete them, add new ones — as long as each added line follows the format.

With Nix:

```sh
nix run . -- list
nix build .#jellyfin-text
nix flake check          # runs the unit tests
```

## Configuration

| Flag | Environment variable | Meaning |
| --- | --- | --- |
| `--url` | `JELLYFIN_URL` | server base URL, e.g. `http://jellyfin:8096` |
| `--api-key` | `JELLYFIN_API_KEY` | API key (needs `--user` or `--user-id` too) |
| `--user` | `JELLYFIN_USER` | user name; password is prompted if not given |
| `--password` | `JELLYFIN_PASSWORD` | password (avoid passing this on shared machines) |
| `--user-id` | `JELLYFIN_USER_ID` | user id, mainly for use with `--api-key` |
| `--timeout` | — | per-request timeout in seconds (default 15) |

The simplest setup for a regular (non-admin) account:

```sh
export JELLYFIN_URL=http://jellyfin:8096
export JELLYFIN_USER=brian
jellyfin-text list    # password will be prompted
```

## File format

```
# jellyfin-text v1
# playlist: Chill Mix
# exported: 2026-12-19

music:   Pink Floyd - Comfortably Numb | The Wall
episode: Breaking Bad - S02E13 - Phoenix
movie:   The Matrix (1999)
```

- One line per item, prefixed with its type: `music:`, `episode:`, or
  `movie:` — case-insensitive, with aliases `song`/`track`/`audio` → music,
  `tv` → episode, `film` → movie.
- `music:` lines are `Artist - Title`, optionally followed by `| Album`.
- `episode:` lines are `Series - S02E13 - Title`.
- `movie:` lines are `Title`, optionally followed by `(1999)`.
- Blank lines and `#` comments are ignored. Anything else is an error with a
  line number, and nothing is changed.

## How import works

1. Every line is matched against your library: episodes by series + season +
   episode number, movies by title (+ year when given), music by title with
   artist and album used to disambiguate.
2. If any line has no match, the playlist is left untouched and the
   unmatched lines are listed. Use `--force` to apply only the matched lines.
3. Otherwise the playlist is cleared and rebuilt in file order. A line may
   appear more than once; duplicates are kept.

## Development

```sh
nix develop                                # python shell
python -m unittest discover -s tests -v   # or: nix flake check
```

The program uses only the Python standard library — no runtime dependencies.
