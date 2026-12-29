"""Merge Spotify scan results from stdin into a bounded song memory file."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


MAX_TRACKS = 500
PROJECT_MEMORY = Path(__file__).resolve().parents[3] / "data" / "song_memory.json"
TRACK_URI = re.compile(r"spotify:track:([a-zA-Z0-9]{22})")


def source_key(source):
    return source["type"], source.get("spotify_uri") or source["name"].strip().casefold()


def merge_labels(previous, incoming, key):
    labels = {key(label): label for label in previous}
    for label in incoming:
        identity = key(label)
        labels[identity] = {**labels.get(identity, {}), **label}
    return list(labels.values())


def categories_for(track):
    categories = [
        {field: source[field] for field in ("type", "name", "spotify_uri") if source.get(field)}
        for source in track["sources"]
    ]
    return merge_labels(track.get("categories", []), categories, source_key)


def merge_tracks(existing, incoming, scanned_at):
    indexed = {}
    new_ids = set()
    for tracks, from_scan in ((existing, False), (incoming, True)):
        for track in tracks:
            match = TRACK_URI.fullmatch(track["spotify_uri"])
            if not match or track["spotify_track_id"] != match[1]:
                raise ValueError("Track ID does not match its Spotify track URI.")
            if not isinstance(track["sources"], list):
                raise ValueError("Track sources must be a list.")
            track_id = match[1]
            previous = indexed.get(track_id, {})
            merged = {**previous, **{key: value for key, value in track.items() if value is not None}}
            merged["sources"] = merge_labels(
                previous.get("sources", []),
                track["sources"],
                lambda source: (*source_key(source), source["match_kind"]),
            )
            merged["categories"] = merge_labels(
                previous.get("categories", []), categories_for(track), source_key
            )
            if not merged["categories"]:
                raise ValueError(f"Track {track_id} has no category or source.")
            if from_scan:
                if not previous or track_id in new_ids:
                    new_ids.add(track_id)
                    merged["first_scanned_at"] = previous.get("first_scanned_at", scanned_at)
                elif previous.get("first_scanned_at"):
                    merged["first_scanned_at"] = previous["first_scanned_at"]
                else:
                    merged.pop("first_scanned_at", None)
                merged["last_scanned_at"] = scanned_at
            indexed[track_id] = merged

    overflow = len(indexed) - MAX_TRACKS
    if overflow > 0:
        incoming_categories = {
            source_key(category) for track in incoming for category in categories_for(track)
        }

        def eviction_order(track_id):
            track = indexed[track_id]
            shares_category = any(
                source_key(category) in incoming_categories for category in track["categories"]
            )
            return track_id in new_ids, not shares_category, track.get("first_scanned_at") or ""

        for track_id in sorted(indexed, key=eviction_order)[:overflow]:
            del indexed[track_id]

    return list(indexed.values())


def read_tracks(data):
    if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
        raise ValueError("Expected a JSON object with a tracks array.")
    return data["tracks"]


def save_memory(path, incoming):
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = os.open(path.parent, os.O_RDONLY)
    temporary = None
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        exists = path.exists()
        memory = json.loads(path.read_text(encoding="utf-8")) if exists else {"tracks": []}
        scanned_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        memory["tracks"] = merge_tracks(read_tracks(memory), incoming, scanned_at)
        if exists:
            mode = stat.S_IMODE(path.stat().st_mode)
        else:
            mode = 0o600
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(memory, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        temporary.chmod(mode)
        os.replace(temporary, path)
        return len(memory["tracks"])
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory", type=Path, default=PROJECT_MEMORY)
    options = parser.parse_args()
    retained = save_memory(options.memory, read_tracks(json.load(sys.stdin)))
    print(f"Retained {retained} distinct tracks.")


if __name__ == "__main__":
    main()
