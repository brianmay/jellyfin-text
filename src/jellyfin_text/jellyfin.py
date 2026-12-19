"""A small, stdlib-only client for the parts of the Jellyfin API we need.

All requests are user-scoped: either an access token from
``/Users/AuthenticateByName`` or an API key plus an explicit user id.
"""

from __future__ import annotations

import hashlib
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import __version__


class JellyfinError(Exception):
    """A request to the Jellyfin server failed."""


def _device_id(base_url: str, username: str) -> str:
    return hashlib.sha256(f"{base_url}::{username}".encode()).hexdigest()[:32]


def _items_of(data: Any) -> list[dict]:
    """Extract the item list from either a bare list or a QueryResult."""
    if isinstance(data, list):
        return [entry for entry in data if isinstance(entry, dict)]
    if isinstance(data, dict):
        return [entry for entry in (data.get("Items") or []) if isinstance(entry, dict)]
    return []


class JellyfinClient:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        if not self.base_url.startswith(("http://", "https://")):
            raise JellyfinError(
                f"server URL must start with http:// or https:// (got {base_url!r})"
            )
        self.token: str | None = None
        self.user_id: str | None = None
        self.timeout = timeout

    # -- request plumbing ------------------------------------------------

    def _url(self, path: str, params: dict[str, Any]) -> str:
        clean = {key: value for key, value in params.items() if value not in (None, "")}
        url = f"{self.base_url}{path}"
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
        return url

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        auth: str | None = None,
    ) -> Any:
        data = None
        headers = {"Accept": "application/json"}
        if auth:
            headers["Authorization"] = auth
        elif self.token:
            headers["Authorization"] = f'MediaBrowser Token="{self.token}"'
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self._url(path, params or {}), data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            detail = self._error_detail(exc)
            suffix = f": {detail}" if detail else ""
            raise JellyfinError(f"{method} {path} failed (HTTP {exc.code}){suffix}") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise JellyfinError(
                    f"timeout after {self.timeout}s talking to {self.base_url}"
                ) from None
            raise JellyfinError(f"cannot reach {self.base_url}: {exc.reason}") from None
        except TimeoutError:
            raise JellyfinError(
                f"timeout after {self.timeout}s talking to {self.base_url}"
            ) from None
        if not payload:
            return None
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            raise JellyfinError(f"{method} {path}: response was not valid JSON") from None

    @staticmethod
    def _error_detail(exc: urllib.error.HTTPError) -> str:
        try:
            data = json.loads(exc.read() or b"")
        except Exception:
            return ""
        if isinstance(data, dict):
            return str(data.get("error") or data.get("message") or "")[:200]
        return ""

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._request("GET", path, params)

    def post(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        return self._request("POST", path, params, body)

    def delete(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._request("DELETE", path, params)

    def _require_user(self) -> None:
        if not self.user_id:
            raise JellyfinError(
                "no user selected; pass --user or --user-id "
                "(or set JELLYFIN_USER / JELLYFIN_USER_ID)"
            )

    # -- authentication ----------------------------------------------------

    def authenticate_by_name(self, username: str, password: str) -> None:
        auth = (
            'MediaBrowser Client="jellyfin-text", Device="jellyfin-text", '
            f'DeviceId="{_device_id(self.base_url, username)}", '
            f'Version="{__version__}"'
        )
        data = self._request(
            "POST",
            "/Users/AuthenticateByName",
            body={"Username": username, "Pw": password},
            auth=auth,
        )
        token = (data or {}).get("AccessToken")
        user = (data or {}).get("User") or {}
        if not token or not user.get("Id"):
            raise JellyfinError(
                "server did not return an access token; check the username and password"
            )
        self.token = token
        self.user_id = user["Id"]

    def users(self) -> list[dict]:
        return _items_of(self.get("/Users"))

    def find_user(self, username: str) -> dict | None:
        wanted = username.casefold()
        for user in self.users():
            if (user.get("Name") or "").casefold() == wanted:
                return user
        return None

    # -- playlists ----------------------------------------------------------

    def playlists(self) -> list[dict]:
        """List the playlists visible to the user.

        Uses the generic /Items query with IncludeItemTypes=Playlist, which
        works on every Jellyfin version — the dedicated GET /Playlists
        endpoint only exists on newer servers and returns 405 on older ones.
        """
        self._require_user()
        return _items_of(
            self.get(
                "/Items",
                params={
                    "includeItemTypes": "Playlist",
                    "recursive": "true",
                    "userId": self.user_id,
                    "sortBy": "SortName",
                },
            )
        )

    def playlist_items(self, playlist_id: str) -> list[dict]:
        self._require_user()
        path = f"/Playlists/{urllib.parse.quote(playlist_id, safe='')}/Items"
        return _items_of(self.get(path, params={"userId": self.user_id}))

    def playlist_item_count(self, playlist_id: str) -> int:
        self._require_user()
        path = f"/Playlists/{urllib.parse.quote(playlist_id, safe='')}/Items"
        data = self.get(path, params={"userId": self.user_id})
        if isinstance(data, dict) and data.get("TotalRecordCount") is not None:
            return int(data["TotalRecordCount"])
        return len(_items_of(data))

    def create_playlist(self, name: str, item_ids: list[str] | None = None) -> dict:
        self._require_user()
        params: dict[str, Any] = {"name": name, "userId": self.user_id}
        if item_ids:
            params["ids"] = ",".join(item_ids)
        data = self.post("/Playlists", params=params)
        if isinstance(data, dict) and data.get("Id"):
            return data
        items = _items_of(data)
        if items and items[0].get("Id"):
            return items[0]
        raise JellyfinError("server did not confirm the new playlist")

    def clear_playlist(self, playlist_id: str) -> int:
        """Remove every entry from a playlist; returns how many were removed.

        There is no portable clear-all endpoint: DELETE on the playlist
        items route removes specific entries by their PlaylistItemId. So we
        fetch the entries first, then remove them by entry id in chunks
        (chunking keeps request URLs short for large playlists).
        """
        self._require_user()
        entries = self.playlist_items(playlist_id)
        entry_ids = [entry.get("PlaylistItemId") for entry in entries]
        if entries and not all(entry_ids):
            raise JellyfinError(
                "the server did not return playlist entry ids "
                "(PlaylistItemId); cannot remove existing items"
            )
        path = f"/Playlists/{urllib.parse.quote(playlist_id, safe='')}/Items"
        for start in range(0, len(entry_ids), 100):
            batch = ",".join(entry_ids[start : start + 100])
            self.delete(path, params={"entryIds": batch})
        return len(entry_ids)

    def add_to_playlist(
        self, playlist_id: str, item_ids: list[str], batch_size: int = 50
    ) -> None:
        self._require_user()
        path = f"/Playlists/{urllib.parse.quote(playlist_id, safe='')}/Items"
        for start in range(0, len(item_ids), batch_size):
            batch = ",".join(item_ids[start : start + batch_size])
            self.post(path, params={"ids": batch, "userId": self.user_id})

    # -- items ----------------------------------------------------------

    def search(self, term: str, item_types: str, limit: int = 40) -> list[dict]:
        self._require_user()
        return _items_of(
            self.get(
                "/Items",
                params={
                    "searchTerm": term,
                    "includeItemTypes": item_types,
                    "userId": self.user_id,
                    "limit": limit,
                },
            )
        )

    def series_episodes(self, series_id: str, season: int) -> list[dict]:
        self._require_user()
        path = f"/Shows/{urllib.parse.quote(series_id, safe='')}/Episodes"
        return _items_of(
            self.get(path, params={"userId": self.user_id, "season": season})
        )
