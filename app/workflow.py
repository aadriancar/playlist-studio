"""Build and refresh ordered playlists using the project memory and Spotify metadata."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import runpy
from secrets import choice
import time
from urllib.parse import urlsplit
from uuid import uuid4

from .spotify import SpotifyError
from .drive_sync import DriveSync, replace_bytes

ROOT = Path(__file__).resolve().parents[1]
SONGS = runpy.run_path(str(ROOT / "skills/song-scanner/scripts/merge_song_memory.py"))
PODCASTS = runpy.run_path(str(ROOT / "skills/podcast-scanner/scripts/merge_podcast_memory.py"))
EPISODES = runpy.run_path(str(ROOT / "skills/podcast-scanner/scripts/select_episode.py"))
PLANNER = runpy.run_path(str(ROOT / "skills/playlist-updater/scripts/plan_update.py"))
DRAFT = runpy.run_path(str(ROOT / "skills/playlist-generator/scripts/draft_slots.py"))
MEMORY = {"song": "tracks", "podcast": "podcasts", "playlist": "playlists"}


def now():
    return datetime.now(timezone.utc).isoformat()


def identifier(value, kind):
    value = value.strip()
    if re.fullmatch(r"[A-Za-z0-9]{22}", value):
        return value
    if value.startswith("spotify:"):
        prefix = f"spotify:{kind}:"
        candidate = value.removeprefix(prefix) if value.startswith(prefix) else ""
    else:
        url = urlsplit(value)
        parts = url.path.strip("/").split("/")
        candidate = parts[-1] if (
            url.scheme == "https" and url.netloc == "open.spotify.com"
            and len(parts) >= 2 and parts[-2] == kind
        ) else ""
    if not re.fullmatch(r"[A-Za-z0-9]{22}", candidate):
        raise ValueError(f"Enter a valid Spotify {kind} link or URI.")
    return candidate


class Store:
    def __init__(self, directory, *, seed=False, sync_drive=False):
        self.directory = directory
        self.drive = None
        self.catalog_cache = {}
        self.match_cache = {}
        self.directory.mkdir(parents=True, exist_ok=True)
        missing = [kind for kind in MEMORY if not self.path(kind).exists()]
        if sync_drive and missing:
            raise ValueError("Restore all three Drive memory files before starting live memory.")
        demo = json.loads((ROOT / "app/demo_catalog.json").read_text(encoding="utf-8")) if seed and missing else {}
        for kind in missing:
            source = ROOT / "data" / self.path(kind).name
            if seed and source.exists():
                rows = json.loads(source.read_text(encoding="utf-8"))[MEMORY[kind]]
            else:
                rows = demo.get(MEMORY[kind], [])
            self.write(kind, rows)
        if sync_drive:
            self.drive = DriveSync(directory)
            self.drive.validate_all()
            for kind in MEMORY:
                self.drive.reconcile(kind)
                # Finish an interrupted local write after checking the Drive version.
                self.drive.reconcile(kind, publish=True)

    def path(self, kind):
        return self.directory / f"{kind}_memory.json"

    def read(self, kind):
        path = self.path(kind)
        if kind in {"song", "podcast"}:
            stat = path.stat()
            version = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            cached = self.catalog_cache.get(kind)
            if cached and cached[0] == version:
                return cached[1]
            rows = json.loads(path.read_text(encoding="utf-8"))[MEMORY[kind]]
            self.catalog_cache[kind] = (version, rows)
            if kind == "song":
                self.match_cache.clear()
            return rows
        return json.loads(path.read_text(encoding="utf-8"))[MEMORY[kind]]

    def write(self, kind, rows, *, expected_rows=None):
        path = self.path(kind)
        original = path.read_bytes() if path.exists() else None
        data = json.loads(original) if original is not None else {}
        if not isinstance(data, dict):
            raise ValueError(f"Invalid {kind} memory.")
        if expected_rows is not None and data.get(MEMORY[kind]) != expected_rows:
            raise ValueError(f"{kind}_memory.json changed. Reload before continuing.")
        data[MEMORY[kind]] = rows
        replace_bytes(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode(), expected=original)
        self.publish(kind)

    def publish(self, kind):
        self.catalog_cache.pop(kind, None)
        if kind == "song":
            self.match_cache.clear()
        if self.drive:
            try:
                self.drive.reconcile(kind, publish=True)
            except ValueError as error:
                raise ValueError(f"{kind}_memory.json is saved locally but Drive sync is unconfirmed. {error}") from error

    def upsert_playlist(self, playlist, *, require_existing=False, expected_record=None):
        rows = self.read("playlist")
        previous = list(rows)
        matches = [i for i, row in enumerate(rows)
                   if row["spotify_playlist_id"] == playlist["spotify_playlist_id"]]
        if len(matches) > 1 or (require_existing and not matches):
            raise ValueError("The saved playlist changed or is ambiguous. Reload before continuing.")
        index = matches[0] if matches else len(rows)
        if expected_record is not None and (not matches or rows[index] != expected_record):
            raise ValueError("The saved playlist changed. Reload before continuing.")
        if matches and "pending_deletion" in rows[index]:
            if "pending_deletion" not in playlist or playlist["pending_deletion"] != rows[index]["pending_deletion"]:
                raise ValueError("This playlist has a pending deletion. Reload before continuing.")
        rows[index:index + 1] = [playlist]
        self.write("playlist", rows, expected_rows=previous)

    def save_songs(self, tracks):
        if not tracks:
            return
        SONGS["save_memory"](self.path("song"), tracks)
        self.publish("song")

    def save_podcasts(self, podcasts):
        if not podcasts:
            return
        PODCASTS["save_memory"](self.path("podcast"), podcasts)
        self.publish("podcast")


def spotify_track(row, source):
    artists = [{"name": artist["name"], "spotify_uri": artist.get("uri")}
               for artist in row.get("artists", [])]
    return {
        "name": row["name"], "spotify_uri": row["uri"], "spotify_track_id": row["id"],
        "spotify_url": (row.get("external_urls") or {}).get("spotify"),
        "artists": artists, "duration_ms": row.get("duration_ms"),
        "playability_status": "NOT_PLAYABLE" if row.get("is_playable") is False else None,
        "sources": [source],
    }


def add_catalog(store, kind, body, spotify=None):
    entity = {"song": "track", "podcast": "show"}[kind]
    item_id = identifier(body.get("url", ""), entity)
    name = body.get("name", "").strip()
    metadata = spotify.api(f"{'tracks' if kind == 'song' else 'shows'}/{item_id}") if spotify else {}
    name = metadata.get("name") or name
    if not name:
        raise ValueError("Enter a title.")
    uri = f"spotify:{entity}:{item_id}"
    url = f"https://open.spotify.com/{entity}/{item_id}"
    if kind == "podcast":
        publisher = str(metadata.get("publisher") or body.get("publisher", "")).strip()
        record = {"spotify_show_id": item_id, "spotify_uri": uri, "spotify_url": url, "name": name}
        if publisher:
            record["publishers"] = [publisher]
        if not metadata:
            record["metadata_source"] = "user_provided_link"
        store.save_podcasts([record])
        return record

    tags = [str(tag).strip() for tag in body.get("genres", []) if str(tag).strip()]
    moods = [str(tag).strip() for tag in body.get("moods", []) if str(tag).strip()]
    artists = [{"name": label.strip()} for label in body.get("artists", []) if label.strip()]
    sources = [{"type": "genre", "name": genre, "match_kind": "manual"} for genre in tags]
    if not sources:
        sources = [{"type": "catalog", "name": "Saved songs", "match_kind": "manual"}]
    record = spotify_track(metadata, sources[0]) if metadata else {
        "spotify_track_id": item_id, "spotify_uri": uri, "spotify_url": url, "name": name,
    }
    record["sources"] = sources
    record["categories"] = [{"type": "mood", "name": mood} for mood in moods]
    if artists and not metadata:
        record["artists"] = artists
    if body.get("bpm"):
        bpm = float(body["bpm"])
        if not 0 < bpm <= 400:
            raise ValueError("Enter a tempo between 1 and 400 BPM.")
        record["bpm"] = bpm
    if body.get("notes", "").strip():
        record["notes"] = body["notes"].strip()
    store.save_songs([record])
    return record


def credited(artists, name, uri=None):
    return any(
        (artist.get("spotify_uri") or artist.get("uri")) == uri
        if uri else artist.get("name", "").strip().casefold() == name.strip().casefold()
        for artist in artists
    )


def source_matches(track, sources, playlist_members=None):
    for selected in sources:
        if selected["type"] == "playlist" and playlist_members is not None:
            members = playlist_members.get(selected.get("spotify_uri"), set())
            if track["spotify_uri"] not in members:
                continue
            return True
        if selected["type"] == "catalog":
            return True
        if selected["type"] == "artist":
            if credited(track.get("artists", []), selected["name"], selected.get("spotify_uri")):
                return True
            continue
        for source in track["sources"]:
            if source["type"] != selected["type"]:
                continue
            if selected["type"] == "playlist" and source.get("match_kind") != "playlist_item":
                continue
            if selected.get("spotify_uri"):
                if source.get("spotify_uri") == selected["spotify_uri"]:
                    return True
            elif source["name"].strip().casefold() == selected["name"].strip().casefold():
                return True
    return False


def source_inputs(config):
    if "sources" in config:
        return [source for selection in config["sources"] for source in source_inputs(selection)]
    kind = config.get("source_type", "catalog")
    if kind == "catalog":
        return [{"type": kind, "name": "Saved songs"}]
    if kind not in {"playlist", "genre", "similar_song", "similar_artist", "artist"}:
        raise ValueError("Choose a valid song source.")
    names = [label.strip() for label in config.get("inputs", []) if label.strip()]
    if not names:
        raise ValueError("Enter a source for the song slots.")
    kinds = {"playlist": "playlist", "similar_song": "track", "similar_artist": "artist", "artist": "artist"}
    sources = []
    for name in names:
        source = {"type": kind, "name": name}
        if kind in kinds:
            try:
                item_id = identifier(name, kinds[kind])
            except ValueError:
                pass
            else:
                source["spotify_uri"] = f"spotify:{kinds[kind]}:{item_id}"
        sources.append(source)
    return sources


def discover(store, sources, spotify, track_pool=None):
    if not spotify:
        return {}
    fresh = []
    playlist_members = {}
    for source in sources:
        kind, name = source["type"], source["name"]
        if kind == "playlist":
            item_id = identifier(source.get("spotify_uri") or name, "playlist")
            source["spotify_uri"] = f"spotify:playlist:{item_id}"
            members = playlist_members.setdefault(source["spotify_uri"], set())
            for item in spotify.pages(f"playlists/{item_id}/items", limit=50):
                row = item.get("item") or item.get("track") or {}
                if row.get("type") == "track" and row.get("id") and not row.get("is_local"):
                    members.add(row["uri"])
                    fresh.append(spotify_track(row, {**source, "match_kind": "playlist_item"}))
        elif kind in {"genre", "similar_artist", "artist"}:
            key = "genre" if kind == "genre" else "artist"
            if source.get("spotify_uri") and key == "artist":
                name = spotify.api(f"artists/{source['spotify_uri'].split(':')[-1]}")["name"]
            page = spotify.api("search", q=f'{key}:"{name.replace(chr(34), "")}"',
                               type="track", limit=10).get("tracks", {})
            for _ in range(10 if kind == "artist" else 1):
                for row in page.get("items", []):
                    if key == "artist" and not credited(row.get("artists", []), name, source.get("spotify_uri")):
                        continue
                    fresh.append(spotify_track(row, {**source, "match_kind": "artist_track" if key == "artist" else "popular"}))
                if kind != "artist" or not page.get("next"):
                    break
                page = spotify.api(page["next"]).get("tracks", {})
        elif kind == "similar_song" and source.get("spotify_uri"):
            seed_id = source["spotify_uri"].split(":")[-1]
            try:
                rows = spotify.api("recommendations", seed_tracks=seed_id, limit=50).get("tracks", [])
            except SpotifyError as error:
                if error.status not in {403, 404}:
                    raise
                rows = []
            if not rows:
                row = spotify.api(f"tracks/{seed_id}")
                artist = next(iter(row.get("artists", [])), None)
                if artist:
                    artist_name = artist["name"].replace('"', "")
                    page = spotify.api("search", q=f'artist:"{artist_name}"', type="track", limit=10).get("tracks", {})
                    for _ in range(10):
                        rows.extend(candidate for candidate in page.get("items", [])
                                    if credited(candidate.get("artists", []), artist["name"], artist.get("uri")))
                        if not page.get("next"):
                            break
                        page = spotify.api(page["next"]).get("tracks", {})
            fresh.extend(spotify_track(row, {**source, "match_kind": "similar"})
                         for row in rows if row.get("uri") and row["uri"] != source["spotify_uri"])

    if fresh:
        if track_pool is not None:
            track_pool.update((track["spotify_uri"], track) for track in fresh)
        store.save_songs(fresh)
    return playlist_members


def song_item(track, sources):
    item = {field: track[field] for field in ("name", "spotify_uri", "spotify_url") if field in track}
    return {**item, "type": "song", "song_sources": sources}


def resolve_seed(store, source, spotify):
    label = source["name"]
    title, _, artist = label.partition(" — ")
    uri = source.get("spotify_uri")

    def matches(row):
        if uri:
            return row["spotify_uri"] == uri
        return (row["name"].strip().casefold() == title.strip().casefold()
                and (not artist or credited(row.get("artists", []), artist)))

    candidates = [row for row in store.read("song") if matches(row)]
    if not candidates and spotify:
        if uri:
            rows = [spotify.api(f"tracks/{uri.split(':')[-1]}")]
        else:
            query = f'track:"{title.replace(chr(34), "")}"'
            if artist:
                query += f' artist:"{artist.replace(chr(34), "")}"'
            rows = spotify.api("search", q=query, type="track", limit=10).get("tracks", {}).get("items", [])
        tracks = (spotify_track(row, source) for row in rows)
        candidates = [track for track in tracks if matches(track)]
    if len(candidates) != 1:
        raise ValueError(f'Could not resolve "{label}" to one seed song. Use its Spotify track link.')
    seed = candidates[0]
    if seed.get("playability_status") == "NOT_PLAYABLE":
        raise ValueError(f'Seed song "{seed["name"]}" is unavailable.')
    source["spotify_uri"] = seed["spotify_uri"]
    store.save_songs([{**seed, "sources": [{**source, "match_kind": "seed"}]}])
    return seed


def resolve_artist(store, source, spotify):
    if source.get("spotify_uri"):
        return
    name = source["name"]
    if spotify:
        artists = spotify.api("search", q=name, type="artist", limit=10).get("artists", {}).get("items", [])
    else:
        artists = [artist for track in store.read("song") for artist in track.get("artists", [])]
    uris = {artist.get("uri") or artist.get("spotify_uri") for artist in artists if credited([artist], name)}
    uris.discard(None)
    if len(uris) > 1 or (spotify and not uris):
        raise ValueError(f'Could not resolve "{name}" to one artist. Use their Spotify artist link.')
    if uris:
        source["spotify_uri"] = uris.pop()


def reserve_seeds(store, types, configs, spotify):
    groups = {}
    for index, (kind, config) in enumerate(zip(types, configs, strict=True)):
        if kind == "song":
            key = json.dumps(config, sort_keys=True)
            if key not in groups:
                groups[key] = (source_inputs(config), [])
            groups[key][1].append(index)
    sources_by_slot, seeds_by_slot, reserved = {}, {}, set()
    for sources, indexes in groups.values():
        seeds = []
        for source in sources:
            if source["type"] == "artist":
                resolve_artist(store, source, spotify)
            if source["type"] != "similar_song":
                continue
            seed = resolve_seed(store, source, spotify)
            if seed["spotify_uri"] not in reserved:
                reserved.add(seed["spotify_uri"])
                seeds.append(seed)
        if len(seeds) > len(indexes):
            raise ValueError("There are more distinct seed songs than song slots for those sources. Add more song slots.")
        sources_by_slot.update((index, sources) for index in indexes)
        seeds_by_slot.update((index, song_item(seed, sources)) for index, seed in zip(indexes, seeds))
    return sources_by_slot, seeds_by_slot, reserved


def candidate_tracks(store, track_pool=None):
    tracks = {track["spotify_uri"]: track for track in store.read("song")}
    for uri, track in (track_pool or {}).items():
        previous = tracks.get(uri, {})
        sources = previous.get("sources", []) + track.get("sources", [])
        tracks[uri] = {**previous, **track, "sources": sources}
    return list(tracks.values())


def related_song(store, sources, used, spotify, scanned, playlist_members=None, track_pool=None):
    tracks = candidate_tracks(store, track_pool)
    seeds = [track for track in tracks if source_matches(track, sources, playlist_members)
             and track.get("playability_status") != "NOT_PLAYABLE"]
    seed_uris = {track["spotify_uri"] for track in seeds}
    artists = [artist for track in seeds for artist in track.get("artists", [])]
    tags = {(tag["type"], tag["name"].casefold()) for track in seeds
            for tag in track.get("categories", []) if tag["type"] in {"genre", "mood"}}

    def eligible(track):
        return track["spotify_uri"] not in used and track.get("playability_status") != "NOT_PLAYABLE"

    def recommended(track):
        return any(source["type"] == "similar_song" and source.get("spotify_uri") in seed_uris
                   for source in track["sources"])

    cached = [track for track in tracks if eligible(track) and (
        recommended(track)
        or any(credited(track.get("artists", []), artist["name"], artist.get("spotify_uri"))
               for artist in artists)
        or any((tag["type"], tag["name"].casefold()) in tags for tag in track.get("categories", []))
    )]
    if cached:
        return choice(cached)
    if spotify:
        requested = {source.get("spotify_uri") for source in sources if source["type"] == "similar_song"}
        for seed in sorted(seeds, key=lambda track: track["spotify_uri"] not in requested):
            uri = seed["spotify_uri"]
            if uri in scanned:
                continue
            scanned.add(uri)
            discover(store, [{"type": "similar_song", "name": seed["name"], "spotify_uri": uri}], spotify)
            matches = [track for track in store.read("song") if eligible(track) and recommended(track)]
            if matches:
                return choice(matches)
    return None


def select_song(store, sources, used, spotify, scanned, playlist_members=None, track_pool=None):
    shuffle = any(source["type"] in {"playlist", "similar_song"} for source in sources)
    def pick():
        store.read("song")  # Invalidate cached matches if the file changed externally.
        key = (json.dumps(sources, sort_keys=True), id(playlist_members), id(track_pool))
        if key not in store.match_cache:
            store.match_cache[key] = [track for track in candidate_tracks(store, track_pool)
                                      if track.get("playability_status") != "NOT_PLAYABLE"
                                      and source_matches(track, sources, playlist_members)]
        matches = [track for track in store.match_cache[key] if track["spotify_uri"] not in used]
        return (choice(matches) if shuffle else matches[0]) if matches else None

    match = pick()
    if not match and spotify:
        direct = [source for source in sources if source["type"] != "similar_song"
                  and not (source["type"] == "playlist" and playlist_members is not None)
                  and ("source", json.dumps(source, sort_keys=True)) not in scanned]
        if direct:
            scanned.update(("source", json.dumps(source, sort_keys=True)) for source in direct)
            discover(store, direct, spotify)
            match = pick()
    if not match:
        match = related_song(store, sources, used, spotify, scanned, playlist_members, track_pool)
    return song_item(match, sources) if match else None


def cached_show_episodes(store, show, excluded, spotify, cache):
    uri = show["spotify_uri"]
    if uri not in cache:
        if spotify:
            page = spotify.api(f"shows/{show['spotify_show_id']}/episodes", limit=20)
            cache[uri] = {"rows": page.get("items", []), "next": page.get("next"), "visited": set()}
            rows = cache[uri]["rows"]
            if rows:
                first = rows[0]
                store.save_podcasts([{
                    **show, "last_episode_check_at": now(),
                    "latest_episode": {"name": first["name"], "spotify_uri": first["uri"],
                                       "spotify_url": (first.get("external_urls") or {}).get("spotify"),
                                       "release_date": first.get("release_date")},
                }])
        else:
            latest = show.get("latest_episode", {})
            item = latest.get("spotify_uri") or f"spotify:episode:{show['spotify_show_id']}"
            cache[uri] = {"rows": [{"name": latest.get("name") or f"{show['name']} · Demo episode",
                                   "uri": item, "release_date": latest.get("release_date"),
                                   "external_urls": {"spotify": latest.get("spotify_url")}}], "next": None}

    entry = cache[uri]
    rows = entry["rows"]
    while entry["next"] and not any(
        row.get("uri") and row["uri"] not in excluded
        and row.get("is_playable") is not False
        and not (row.get("resume_point") or {}).get("fully_played")
        and not (row.get("resume_point") or {}).get("resume_position_ms")
        for row in rows
    ):
        next_url = entry["next"]
        if next_url in entry["visited"] or len(entry["visited"]) >= 200:
            raise SpotifyError("Spotify did not provide a complete podcast episode list.")
        page = spotify.api(next_url)
        entry["visited"].add(next_url)
        rows.extend(page.get("items", []))
        entry["next"] = page.get("next")
    return [{
        **row, "display": {"played_ms": (row.get("resume_point") or {}).get("resume_position_ms")},
        "playback": {"status": "NOT_PLAYABLE" if row.get("is_playable") is False else "UNKNOWN"},
    } for row in rows]


def select_podcast(store, show_uris, excluded, spotify=None, cache=None):
    cache = {} if cache is None else cache
    shows = {row["spotify_uri"]: row for row in store.read("podcast")}
    selected, candidates = [], []
    for uri in dict.fromkeys(show_uris):
        show = shows.get(uri)
        if not show:
            continue
        selected.append({"name": show["name"], "spotify_uri": uri})
        episodes = cached_show_episodes(store, show, excluded, spotify, cache)
        candidates.append({"spotify_uri": uri, "episodes": episodes})
    consumed = [episode["uri"] for group in candidates for episode in group["episodes"]
                if (episode.get("resume_point") or {}).get("fully_played")]
    result = EPISODES["select_episode"](candidates, consumed, excluded)
    episode = result["episode"]
    if not episode:
        return None
    return {"type": "podcast", "name": episode["name"], "spotify_uri": episode["uri"],
            "spotify_url": (episode.get("external_urls") or {}).get("spotify"),
            "show_uri": result["show_uri"], "show_name": shows[result["show_uri"]]["name"],
            "release_date": episode.get("release_date"), "podcast_shows": selected}


def generate(store, body, report, spotify=None):
    store.match_cache.clear()
    count, layout = body.get("count"), body.get("layout")
    if not isinstance(count, int) or not 1 <= count <= 100:
        raise ValueError("Choose 1 to 100 playlist items.")
    choices = body.get("choices", [])
    types = DRAFT["draft_slots"](count, layout, body.get("gap"), choices)
    configs = body.get("slots", [])
    name, description = body.get("name", "").strip(), body.get("description", "").strip()
    if len(types) != count or len(configs) != count or not name or len(name) > 100 or len(description) > 300:
        raise ValueError("Complete the draft and enter a valid name and description.")
    report(3, "Resolving seed songs")
    sources_by_slot, seeds_by_slot, used = reserve_seeds(store, types, configs, spotify)
    items, scanned, cache = [], set(), {}
    for index, (kind, config) in enumerate(zip(types, configs, strict=True), 1):
        report(5 + round(65 * (index - 1) / count), f"Finding item {index} of {count}")
        if kind == "song":
            sources = sources_by_slot[index - 1]
            item = seeds_by_slot.get(index - 1) or select_song(
                store, sources, used, spotify, scanned,
            )
        else:
            item = select_podcast(store, config.get("shows", []), used, spotify, cache)
        if not item:
            raise ValueError(f"Slot {index} needs another eligible {kind}. Back up and try more sources.")
        used.add(item["spotify_uri"])
        items.append({**item, "position": index})
        if not spotify:
            time.sleep(0.12)
    report(72, "Creating your playlist")
    info = spotify.api("me/playlists", method="POST", body={"name": name, "description": description, "public": False}) if spotify else {"id": uuid4().hex[:22]}
    record = {
        "name": name, "description": description, "spotify_playlist_id": info["id"],
        "spotify_uri": info.get("uri"), "spotify_url": (info.get("external_urls") or {}).get("spotify"),
        "created_by": "playlist-studio", "layout": layout, "mode": "songs_only" if layout == "songs_only" else "songs_and_podcasts",
        "requested_item_count": count, "items": items, "created_at": now(),
        "confirmed_item_count": 0, "status": "in_progress", "demo": spotify is None,
    }
    if layout == "generic":
        record["songs_between_podcasts"] = body["gap"]
    store.upsert_playlist(record)
    order = [item["spotify_uri"] for item in items]
    report(86, "Verifying the playlist order")
    if spotify:
        if spotify.playlist_uris(info["id"]):
            raise ValueError("The new playlist already contains items. It was left for review.")
        spotify.add(info["id"], order)
        if spotify.playlist_uris(info["id"]) != order:
            raise ValueError("Spotify did not return the expected playlist order. The draft was retained for review.")
        record["confirmed_item_count"] = count
        record["library_saved"] = False
        store.upsert_playlist(record)
        report(95, "Saving to Your Library")
        try:
            spotify.api("me/library", method="PUT", uris=info.get("uri") or f"spotify:playlist:{info['id']}")
        except SpotifyError as error:
            record["last_error"] = str(error)
            store.upsert_playlist(record)
            raise ValueError(f"Created {name} with {count} items, but Spotify did not confirm the library save. {error}") from error
        record["library_saved"] = True
    record.update(status="complete", confirmed_item_count=count)
    store.upsert_playlist(record)
    report(100, "Playlist ready")
    return {"playlist": record, "message": f"Created {name} with {count} items."}


def update(store, report, spotify=None):
    records = [row for row in store.read("playlist")
               if not row.get("test_fixture") and bool(row.get("demo")) == (spotify is None)]
    playlists = [row for row in records if row["status"] == "complete" and "pending_deletion" not in row]
    changed, unchanged = [], []
    issues = [f"{row['name']}: deletion is pending; resolve it before refreshing."
              for row in records if "pending_deletion" in row]
    run_cache = {"shows": {}, "scanned": set(), "members": {}, "tracks": {}}
    for index, record in enumerate(playlists):
        report(10 + round(80 * index / len(playlists)), f"Refreshing {record['name']}")
        try:
            count, shortfalls = refresh_record(store, record, spotify, run_cache)
            (changed if count else unchanged).append({"name": record["name"], "items": count})
            issues.extend(f"{record['name']}: {issue}" for issue in shortfalls)
        except ValueError as error:
            issues.append(f"{record['name']}: {error}")
        if not spotify:
            time.sleep(0.2)
    report(100, "Refresh finished")
    message = f"Updated {len(changed)} playlist{'s' if len(changed) != 1 else ''}."
    if not playlists:
        message = "No playlists are eligible for refresh yet."
    return {"message": message, "changed": changed, "unchanged": unchanged, "issues": issues}


def refresh_record(store, record, spotify, run_cache=None):
    if "pending_deletion" in record:
        raise ValueError("This playlist has a pending deletion.")
    store.match_cache.clear()
    if run_cache is None:
        run_cache = {"shows": {}, "scanned": set(), "members": {}, "tracks": {}}
    id_ = record["spotify_playlist_id"]
    original = record["items"]
    before = [item["spotify_uri"] for item in original]
    pending = record.get("pending_update")
    if not pending and spotify and spotify.playlist_uris(id_) != before:
        raise ValueError("Spotify's playlist order differs from the saved order. No changes were applied.")
    if not pending:
        target, shortfalls = [], []
        cache, scanned = run_cache["shows"], run_cache["scanned"]
        playlist_members = None
        track_pool = run_cache["tracks"]
        if spotify:
            # Refresh complete playlist membership before drawing from the pool.
            playlist_sources = {}
            for item in original:
                if item["type"] == "song":
                    for source in item.get("song_sources", []):
                        if source["type"] == "playlist":
                            key = source.get("spotify_uri") or source["name"]
                            playlist_sources[key] = source
            missing_sources = [source for key, source in playlist_sources.items() if key not in run_cache["members"]]
            if missing_sources:
                run_cache["members"].update(discover(store, missing_sources, spotify, track_pool))
            if playlist_sources:
                playlist_members = run_cache["members"]
        used = set()
        collision = False
        for index, item in enumerate(original, 1):
            if item["type"] == "song":
                sources = item.get("song_sources", [])
                other = select_song(store, sources, used, spotify, scanned, playlist_members, track_pool) if sources else None
            else:
                shows = [show["spotify_uri"] for show in item.get("podcast_shows", [])]
                shows = shows or ([item["show_uri"]] if item.get("show_uri") else [])
                excluded = {row["spotify_uri"] for row in original[index:] + target if row["type"] == "podcast"}
                other = select_podcast(store, shows, excluded, spotify, cache)
            if not other:
                shortfalls.append(f"kept slot {index}; no eligible replacement")
            selected = {**item, **(other or {})}
            if item["type"] == "song" and selected["spotify_uri"] in used:
                collision = True
            target.append(selected)
            if item["type"] == "song":
                used.add(selected["spotify_uri"])
        if collision:
            target = [old if old["type"] == "song" else new
                      for old, new in zip(original, target, strict=True)]
            shortfalls.append("kept songs to avoid duplicate tracks")
        after = [item["spotify_uri"] for item in target]
        operations = PLANNER["plan_update"](before, after)
        if not operations:
            return 0, shortfalls
        pending = {"items": target, "operations": operations, "next_operation": 0,
                   "before": before, "shortfalls": shortfalls}
    if spotify:
        if pending.get("after"):
            live = spotify.playlist_uris(id_)
            if live != pending["after"]:
                raise ValueError("An interrupted Spotify operation needs review. No further changes were applied.")
            pending.update(next_operation=pending["next_operation"] + 1, before=live)
            pending.pop("after")
        for index in range(pending["next_operation"], len(pending["operations"])):
            operation = pending["operations"][index]
            if spotify.playlist_uris(id_) != pending["before"]:
                raise ValueError("Spotify's order changed during the update. Remaining edits were stopped.")
            predicted = PLANNER["apply_operation"](pending["before"], operation)
            pending.update(next_operation=index, after=predicted)
            record["pending_update"] = pending
            store.upsert_playlist(record, require_existing=True)
            if operation["operation"] == "add":
                spotify.add(id_, operation["uris"], operation["position"])
            else:
                spotify.remove(id_, operation["uris"])
            if spotify.playlist_uris(id_) != predicted:
                raise ValueError("Spotify did not return the expected order. Progress was retained.")
            pending.update(next_operation=index + 1, before=predicted)
            pending.pop("after")
            store.upsert_playlist(record, require_existing=True)
    target_order = [item["spotify_uri"] for item in pending["items"]]
    if spotify and spotify.playlist_uris(id_) != target_order:
        raise ValueError("Spotify's final order differs from the intended order. The pending update was retained.")
    record["items"] = pending["items"]
    record["last_updated_at"] = now()
    record.pop("pending_update", None)
    store.upsert_playlist(record, require_existing=True)
    return sum(a != b for a, b in zip(before, [row["spotify_uri"] for row in record["items"]], strict=True)), pending.get("shortfalls", [])
