"""Check the updater's shared state before any Spotify mutation."""

import argparse
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
PLAYLIST_URI = re.compile(r"spotify:playlist:[A-Za-z0-9]{22}")
FILES = ("playlist_memory.json", "song_memory.json", "podcast_memory.json")


def drive_status(data_dir, acknowledge=None):
    """Track the last verified Drive bytes without storing credentials."""
    manifest = data_dir / "drive.json"
    config = json.loads(manifest.read_text(encoding="utf-8"))
    files = config["files"]
    if set(files) != set(FILES) or len({entry["id"] for entry in files.values()}) != len(FILES):
        raise ValueError("Expected three distinct Drive memory files.")
    status = {}
    for name in FILES:
        digest = hashlib.sha256((data_dir / name).read_bytes()).hexdigest()
        entry = files[name]
        if acknowledge == name:
            entry["sha256"] = digest
        status[name] = {"id": entry["id"], "baseline": entry["sha256"], "local": digest,
                        "changed": digest != entry["sha256"]}
    if acknowledge:
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile("w", dir=data_dir, prefix=".drive-", delete=False) as out:
            json.dump(config, out, indent=2)
            out.write("\n")
        Path(out.name).replace(manifest)
    return status


def read_array(data_dir, subject, key):
    data = json.loads((data_dir / f"{subject}_memory.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        raise ValueError(f"{subject}_memory.json must contain a {key} array.")
    if any(not isinstance(record, dict) for record in data[key]):
        raise ValueError(f"{subject}_memory.json has an invalid {key} record.")
    return data[key]


def eligible_playlists(data_dir):
    read_array(data_dir, "song", "tracks")
    read_array(data_dir, "podcast", "podcasts")
    playlists = read_array(data_dir, "playlist", "playlists")
    eligible = []
    seen = set()
    for record in playlists:
        if record.get("test_fixture") or record.get("demo") or record.get("status") != "complete":
            continue
        uri = record.get("spotify_uri")
        if not isinstance(uri, str) or not PLAYLIST_URI.fullmatch(uri):
            raise ValueError("A completed playlist is missing a valid Spotify playlist URI.")
        if uri in seen:
            raise ValueError(f"Duplicate playlist record for {uri}.")
        seen.add(uri)
        if not isinstance(record.get("items"), list):
            raise ValueError(f"Playlist {uri} has no saved slot list.")
        if "pending_deletion" in record:
            continue
        eligible.append(uri)
    return eligible


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--drive-status", action="store_true")
    parser.add_argument("--acknowledge", choices=FILES, help="Record a verified Drive readback.")
    options = parser.parse_args()
    try:
        playlists = eligible_playlists(options.data_dir)
        result = {"eligible_playlist_count": len(playlists), "playlists": playlists}
        if options.drive_status or options.acknowledge:
            result["drive"] = drive_status(options.data_dir, options.acknowledge)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Updater preflight failed: {error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
