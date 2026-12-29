"""Merge Spotify show records into the capped podcast memory."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

MAX_PODCASTS = 50
SHOW_URI = re.compile(r"spotify:show:([A-Za-z0-9]{22})")
DEFAULT_MEMORY = Path(__file__).resolve().parents[3] / "data/podcast_memory.json"


def merge_podcasts(current, incoming):
    if not isinstance(current, list) or not isinstance(incoming, list):
        raise ValueError("Podcast memory must contain a podcasts array.")
    shows = {}
    for records in (current, incoming):
        for record in records:
            uri = SHOW_URI.fullmatch(record.get("spotify_uri", ""))
            if not uri or uri[1] != record.get("spotify_show_id") or not record.get("name"):
                raise ValueError("A podcast record needs a matching Spotify show ID, URI and name.")
            previous = shows.get(uri[1], {})
            shows[uri[1]] = {**previous, **record}
    return list(shows.values())[-MAX_PODCASTS:]


def save_memory(path, incoming):
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = os.open(path.parent, os.O_RDONLY)
    temporary = None
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"podcasts": []}
        if not isinstance(current, dict) or "podcasts" not in current:
            raise ValueError("Podcast memory must contain a podcasts array.")
        current["podcasts"] = merge_podcasts(current["podcasts"], incoming)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(current, file, ensure_ascii=False, indent=2)
            file.write("\n")
        temporary.replace(path)
        return len(current["podcasts"])
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory", type=Path, default=DEFAULT_MEMORY)
    path = parser.parse_args().memory
    incoming = json.load(sys.stdin)["podcasts"]
    print(f"Retained {save_memory(path, incoming)} distinct podcasts.")


if __name__ == "__main__":
    main()
