"""Prepare or finish one confirmed playlist deletion. Sync after each write."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.drive_sync import replace_bytes
from app.playlist_deletion import eligible, finish, prepare


class Memory:
    def __init__(self, directory):
        self.path = directory / "playlist_memory.json"

    def read(self, kind):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        rows = data.get("playlists")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("Invalid playlist memory.")
        return rows

    def write(self, kind, rows, *, expected_rows=None):
        original = self.path.read_bytes()
        data = json.loads(original)
        if expected_rows is not None and data.get("playlists") != expected_rows:
            raise ValueError("playlist_memory.json changed. Reload before continuing.")
        data["playlists"] = rows
        replace_bytes(self.path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode(), expected=original)

    def upsert_playlist(self, record, *, expected_record=None):
        rows = self.read("playlist")
        indexes = [i for i, row in enumerate(rows)
                   if row.get("spotify_playlist_id") == record["spotify_playlist_id"]]
        if len(indexes) != 1:
            raise ValueError("Playlist record changed or is ambiguous.")
        if expected_record is not None and rows[indexes[0]] != expected_record:
            raise ValueError("The saved playlist changed. Reload before continuing.")
        previous = list(rows)
        rows[indexes[0]] = record
        self.write("playlist", rows, expected_rows=previous)

    def publish(self, kind):
        # The calling connector workflow must sync and verify each write.
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("list", "prepare", "finish"))
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--id")
    parser.add_argument("--account-id", help="Verified Spotify owner/account ID")
    parser.add_argument("--confirmed-not-saved", action="store_true",
                        help="Spotify confirmed NOT_SAVED for this account and playlist")
    args = parser.parse_args()
    memory = Memory(args.data_dir)
    try:
        if args.action == "list":
            result = [{key: row.get(key) for key in
                       ("name", "spotify_playlist_id", "spotify_uri", "pending_deletion")}
                      for row in memory.read("playlist") if eligible(row, demo=False)]
        else:
            if not args.account_id:
                raise ValueError("A verified account ID is required.")
            if args.action == "prepare":
                row = prepare(memory, args.id, demo=False, account_id=args.account_id)
                result = {"name": row["name"], "spotify_uri": row.get("spotify_uri")}
            else:
                if not args.confirmed_not_saved:
                    raise ValueError("Confirm Spotify library removal before finishing.")
                result = {"name": finish(memory, args.id, demo=False, account_id=args.account_id)}
        print(json.dumps(result))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Playlist deletion failed: {error}\n")


if __name__ == "__main__":
    main()
