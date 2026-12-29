"""Select an episode from Spotify collection results without calling Spotify."""

from collections import deque
from datetime import date
import json
import re
import sys


EPISODE_URI = re.compile(r"spotify:episode:[A-Za-z0-9]{22}")
RELEASE_DATE = re.compile(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?")


def release_date(episode):
    raw = episode.get("release_date") or ""
    if not RELEASE_DATE.fullmatch(raw):
        return None
    try:
        return date.fromisoformat((raw + "-01" * (2 - raw.count("-"))))
    except ValueError:
        return None


def has_progress(episode):
    value = (episode.get("display") or {}).get("played_ms")
    return str(value).isdigit() and int(value) > 0


def select_episode(shows, consumed_uris=(), excluded_uris=()):
    """Walk the newest candidates, alternating shows after a confirmed play."""
    consumed = set(consumed_uris)
    excluded = set(excluded_uris)
    queues = []
    for show in shows:
        episodes = {}
        for episode in show["episodes"]:
            uri = episode.get("uri") or ""
            if not EPISODE_URI.fullmatch(uri):
                continue
            parent_uri = (episode.get("parent") or {}).get("uri")
            if parent_uri and parent_uri != show["spotify_uri"]:
                continue
            if uri in excluded or (episode.get("playback") or {}).get("status") == "NOT_PLAYABLE":
                continue
            if has_progress(episode):
                consumed.add(uri)
            episodes.setdefault(uri, episode)
        candidates = list(episodes.values())
        if all(release_date(episode) is not None for episode in candidates):
            candidates.sort(key=release_date, reverse=True)
        queues.append(deque(candidates))

    last_consumed_show = None
    release_order_uncertain = False
    while available := [index for index, queue in enumerate(queues) if queue]:
        alternatives = [index for index in available if index != last_consumed_show]
        choices = alternatives or available
        heads = [queues[index][0] for index in choices]
        if len(heads) > 1 and any(
            release_date(episode) is None or len(episode["release_date"]) != 10 for episode in heads
        ):
            release_order_uncertain = True
        index = max(choices, key=lambda index: release_date(queues[index][0]) or date.min)
        episode = queues[index].popleft()
        if episode["uri"] in consumed:
            last_consumed_show = index
            continue
        return {
            "episode": episode,
            "show_uri": shows[index]["spotify_uri"],
            "release_order_uncertain": release_order_uncertain or release_date(episode) is None,
        }

    return {"episode": None, "release_order_uncertain": release_order_uncertain}


def main():
    data = json.load(sys.stdin)
    result = select_episode(
        data["shows"], data.get("consumed_uris", []), data.get("excluded_uris", [])
    )
    json.dump(result, sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
