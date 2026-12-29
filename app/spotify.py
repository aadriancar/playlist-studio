"""Spotify catalog metadata and playlist mutations for the standalone app."""

import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


class SpotifyError(ValueError):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")
REDIRECT_URI = os.environ.get("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:3000/auth/callback")
SCOPES = "playlist-modify-private playlist-modify-public playlist-read-private user-read-recently-played user-read-playback-position"


def connect_url(state):
    return "https://accounts.spotify.com/authorize?" + urlencode({
        "client_id": CLIENT_ID, "response_type": "code", "scope": SCOPES,
        "redirect_uri": REDIRECT_URI, "state": state,
    })


def request(url, *, method="GET", token=None, body=None, form=False):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        body = (urlencode(body) if form else json.dumps(body)).encode()
    try:
        with urlopen(Request(url, body, headers, method=method), timeout=15) as response:
            content = response.read()
            return json.loads(content) if content else {}
    except HTTPError as error:
        if error.code == 429:
            raise SpotifyError("Spotify is rate limiting requests. Try again in a moment.", 429) from error
        messages = {401: "Spotify authorization expired. Reconnect your account.",
                    403: "Spotify denied access to this item or operation.",
                    404: "Spotify could not find this item."}
        raise SpotifyError(messages.get(error.code, f"Spotify returned HTTP {error.code}."), error.code) from error
    except (TimeoutError, URLError) as error:
        raise SpotifyError("Spotify did not respond. Any unfinished playlist edit can be checked on retry.") from error


def exchange(**params):
    result = request("https://accounts.spotify.com/api/token", method="POST", form=True, body={
        **params, "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
    })
    result["expires_at"] = time.time() + result.get("expires_in", 3600)
    return result


class Spotify:
    def __init__(self, session):
        self.session = session

    def api(self, path, *, method="GET", body=None, **params):
        token = self.session.get("token", {})
        if not token:
            raise SpotifyError("Connect Spotify before using live mode.", 401)
        if time.time() >= token["expires_at"] - 30:
            fresh = exchange(grant_type="refresh_token", refresh_token=token["refresh_token"])
            self.session["token"] = token = {**token, **fresh}
        if path.startswith("https://"):
            if urlsplit(path).netloc != "api.spotify.com":
                raise SpotifyError("Spotify returned an unexpected pagination URL.")
            url = path
        else:
            url = "https://api.spotify.com/v1/" + path
        if params:
            url += "?" + urlencode(params)
        return request(url, method=method, token=token["access_token"], body=body)

    def pages(self, path, **params):
        for _ in range(200):
            page = self.api(path, **params)
            yield from page.get("items", [])
            path = page.get("next")
            if not path:
                return
            params = {}
        raise SpotifyError("Spotify returned too many pages to verify the complete list.")

    def playlist_uris(self, playlist_id):
        uris = []
        for row in self.pages(f"playlists/{playlist_id}/items", limit=50, additional_types="track,episode"):
            uri = (row.get("item") or row.get("track") or {}).get("uri")
            if not uri or not uri.startswith(("spotify:track:", "spotify:episode:")):
                raise SpotifyError("A playlist item could not be verified. Its order was preserved.")
            uris.append(uri)
        return uris

    def add(self, playlist_id, uris, position=None):
        body = {"uris": uris}
        if position is not None:
            body["position"] = position
        self.api(f"playlists/{playlist_id}/items", method="POST", body=body)

    def remove(self, playlist_id, uris):
        self.api(f"playlists/{playlist_id}/items", method="DELETE", body={"items": [{"uri": uri} for uri in uris]})
