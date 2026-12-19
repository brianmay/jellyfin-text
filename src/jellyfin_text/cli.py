"""Command-line interface for jellyfin-text."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
from datetime import date

from . import __version__
from .jellyfin import JellyfinClient, JellyfinError
from .matching import EntryResolver
from .textfmt import Entry, FormatError, entry_from_item, parse_text

_PLAYLIST_HEADER_RE = re.compile(r"^#\s*playlist:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def _from_env(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value else None


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--url",
        default=_from_env("JELLYFIN_URL"),
        help="Jellyfin server URL, e.g. http://jellyfin:8096 (env JELLYFIN_URL)",
    )
    parser.add_argument(
        "--api-key", default=_from_env("JELLYFIN_API_KEY"), help="API key (env JELLYFIN_API_KEY)"
    )
    parser.add_argument(
        "--user", default=_from_env("JELLYFIN_USER"), help="user name (env JELLYFIN_USER)"
    )
    parser.add_argument(
        "--password",
        default=_from_env("JELLYFIN_PASSWORD"),
        help="password (env JELLYFIN_PASSWORD; prompted if omitted)",
    )
    parser.add_argument(
        "--user-id",
        default=_from_env("JELLYFIN_USER_ID"),
        help="user id, mainly for use with --api-key (env JELLYFIN_USER_ID)",
    )
    parser.add_argument(
        "--timeout", type=float, default=15.0, help="per-request timeout in seconds (default 15)"
    )


def _connect(args: argparse.Namespace) -> JellyfinClient:
    if not args.url:
        raise SystemExit("error: no server URL; pass --url or set JELLYFIN_URL")
    try:
        client = JellyfinClient(args.url, timeout=args.timeout)
    except JellyfinError as exc:
        raise SystemExit(f"error: {exc}") from None

    if args.api_key:
        client.token = args.api_key
        if args.user_id:
            client.user_id = args.user_id
        elif args.user:
            found = client.find_user(args.user)
            if found is None:
                raise SystemExit(f"error: no Jellyfin user named {args.user!r}")
            client.user_id = found["Id"]
        else:
            raise SystemExit(
                "error: --api-key also needs --user or --user-id for playlist access"
            )
    elif args.user:
        password = args.password or getpass.getpass(
            f"Password for {args.user} at {args.url}: "
        )
        try:
            client.authenticate_by_name(args.user, password)
        except JellyfinError as exc:
            raise SystemExit(f"error: {exc}") from None
    else:
        raise SystemExit(
            "error: no credentials; pass --user (password is prompted) or --api-key, "
            "or set JELLYFIN_USER / JELLYFIN_API_KEY"
        )
    return client


def _find_playlist(client: JellyfinClient, name_or_id: str) -> dict | None:
    playlists = client.playlists()
    for playlist in playlists:
        if (playlist.get("Id") or "").lower() == name_or_id.lower():
            return playlist
    same_name = [
        playlist
        for playlist in playlists
        if (playlist.get("Name") or "").casefold() == name_or_id.casefold()
    ]
    if len(same_name) == 1:
        return same_name[0]
    if len(same_name) > 1:
        listing = "\n".join(
            f"  {playlist.get('Name')}  {playlist.get('Id')}" for playlist in same_name
        )
        raise SystemExit(
            f"error: multiple playlists named {name_or_id!r}; use an id instead:\n{listing}"
        )
    return None


def _playlist_from_header(text: str) -> str | None:
    match = _PLAYLIST_HEADER_RE.search(text)
    return match.group(1) if match else None


def cmd_list(client: JellyfinClient, args: argparse.Namespace) -> int:
    playlists = client.playlists()
    if not playlists:
        print("no playlists found for this user")
        return 0
    width = max(len(playlist.get("Name") or "?") for playlist in playlists)
    for playlist in playlists:
        count = client.playlist_item_count(playlist["Id"])
        name = playlist.get("Name") or "?"
        print(f"{name:<{width}}  {count:>4} items  {playlist.get('Id', '')}")
    return 0


def cmd_export(client: JellyfinClient, args: argparse.Namespace) -> int:
    playlist = _find_playlist(client, args.playlist)
    if playlist is None:
        raise SystemExit(
            f"error: no playlist named {args.playlist!r} "
            "(try 'jellyfin-text list' to see playlists)"
        )

    # One request: the playlist-items endpoint returns the full DTOs in
    # playlist order (Name, Type, Artists/Album, season/episode numbers).
    items = [item for item in client.playlist_items(playlist["Id"]) if item.get("Id")]

    lines = [
        "# jellyfin-text v1",
        f"# playlist: {playlist.get('Name', '')}",
        f"# exported: {date.today().isoformat()}",
    ]
    skipped = 0
    for item in items:
        entry = entry_from_item(item)
        if entry is None:
            skipped += 1
            print(
                f"warning: cannot represent {item.get('Name')!r} "
                f"({item.get('Type')}) in text; skipped",
                file=sys.stderr,
            )
            continue
        lines.append(entry.render())
    text = "\n".join(lines) + "\n"

    destination = args.output or f"{playlist.get('Name', 'playlist')}.txt"
    if destination == "-":
        sys.stdout.write(text)
    else:
        with open(destination, "w", encoding="utf-8") as handle:
            handle.write(text)
    suffix = f" ({skipped} skipped)" if skipped else ""
    print(
        f"exported {len(items) - skipped} items to {destination}{suffix}",
        file=sys.stderr,
    )
    return 0


def cmd_import(client: JellyfinClient, args: argparse.Namespace) -> int:
    try:
        with open(args.file, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise SystemExit(f"error: cannot read {args.file}: {exc}") from None

    try:
        entries = parse_text(text)
    except FormatError as exc:
        raise SystemExit(f"error: {args.file}: {exc}") from None

    target = args.playlist or _playlist_from_header(text)
    if not target:
        raise SystemExit(
            "error: no playlist given and the file has no '# playlist: …' header"
        )

    if not entries and not args.force:
        raise SystemExit("error: the file has no entries; use --force to empty the playlist")

    print(
        f"resolving {len(entries)} entries against {client.base_url} …",
        file=sys.stderr,
    )
    resolver = EntryResolver(client)
    resolved: list[str] = []
    unmatched: list[Entry] = []
    for entry in entries:
        item_id = resolver.resolve(entry)
        if item_id:
            resolved.append(item_id)
        else:
            unmatched.append(entry)
            print(f"  no match: {entry.render()}", file=sys.stderr)

    if unmatched and not args.force:
        print(
            f"error: {len(unmatched)} of {len(entries)} lines had no match; "
            "nothing was changed (use --force to apply only the matched lines)",
            file=sys.stderr,
        )
        raise SystemExit(1)

    playlist = _find_playlist(client, target)
    created = False
    if playlist is None:
        if not args.create:
            raise SystemExit(f"error: no playlist named {target!r}; use --create to create it")
        playlist = client.create_playlist(target)
        created = True

    removed = 0 if created else client.clear_playlist(playlist["Id"])
    if resolved:
        client.add_to_playlist(playlist["Id"], resolved)

    summary = f"playlist {target!r}: removed {removed}, added {len(resolved)}"
    if unmatched:
        summary += f", skipped {len(unmatched)} unmatched"
    print(summary)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jellyfin-text",
        description=(
            "Export Jellyfin playlists to editable plain-text files and "
            "import them back (the playlist is replaced to match the file)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_command(name: str, help_text: str) -> argparse.ArgumentParser:
        subparser = subparsers.add_parser(name, help=help_text)
        _add_common_arguments(subparser)
        return subparser

    list_parser = add_command("list", "list playlists with their ids and item counts")
    list_parser.set_defaults(func=cmd_list)

    export_parser = add_command("export", "export a playlist to a text file")
    export_parser.add_argument("playlist", help="playlist name or id")
    export_parser.add_argument(
        "-o",
        "--output",
        help="output file (default: '<playlist>.txt'; use '-' for stdout)",
    )
    export_parser.set_defaults(func=cmd_export)

    import_parser = add_command("import", "import a text file into a playlist")
    import_parser.add_argument("file", help="text file to import")
    import_parser.add_argument(
        "playlist",
        nargs="?",
        help="target playlist name or id (default: the '# playlist:' header)",
    )
    import_parser.add_argument(
        "--create",
        action="store_true",
        help="create the playlist if it does not exist",
    )
    import_parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "apply the matched lines even if some are unmatched "
            "(also allows emptying a playlist with an empty file)"
        ),
    )
    import_parser.set_defaults(func=cmd_import)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        client = _connect(args)
        result = args.func(client, args)
        return int(result or 0)
    except JellyfinError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
