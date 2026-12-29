import json
from pathlib import Path
import random
import runpy
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = runpy.run_path(str(ROOT / "preflight/check_updater.py"))
DRAFT = runpy.run_path(str(ROOT / "skills/playlist-generator/scripts/draft_slots.py"))
PLANNER = runpy.run_path(str(ROOT / "skills/playlist-updater/scripts/plan_update.py"))
EPISODES = runpy.run_path(str(ROOT / "skills/podcast-scanner/scripts/select_episode.py"))
MEMORY = runpy.run_path(str(ROOT / "skills/song-scanner/scripts/merge_song_memory.py"))


def uri(index, kind="track"):
    return f"spotify:{kind}:{index:022}"


def track(index, genre):
    return {
        "spotify_track_id": f"{index:022}",
        "spotify_uri": uri(index),
        "name": f"Track {index}",
        "sources": [{"type": "genre", "name": genre, "match_kind": "popular"}],
    }


class UpdaterPreflightTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        (self.data / "song_memory.json").write_text('{"tracks": []}', encoding="utf-8")
        (self.data / "podcast_memory.json").write_text('{"podcasts": []}', encoding="utf-8")

    def write_playlists(self, records):
        (self.data / "playlist_memory.json").write_text(
            json.dumps({"playlists": records}), encoding="utf-8"
        )

    def test_scheduled_selection_excludes_test_and_incomplete_playlists(self):
        ready = {"spotify_uri": uri(1, "playlist"), "status": "complete", "items": []}
        self.write_playlists([
            ready, {**ready, "spotify_uri": uri(2, "playlist"), "test_fixture": True},
            {**ready, "spotify_uri": uri(3, "playlist"), "status": "in_progress"},
        ])
        self.assertEqual(PREFLIGHT["eligible_playlists"](self.data), [ready["spotify_uri"]])

    def test_preflight_ignores_app_demo_without_spotify_uri(self):
        self.write_playlists([{"demo": True, "status": "complete", "items": []}])
        self.assertEqual(PREFLIGHT["eligible_playlists"](self.data), [])

    def test_missing_memory_prevents_spotify_updates(self):
        with self.assertRaises(FileNotFoundError):
            PREFLIGHT["eligible_playlists"](self.data)

    def test_drive_acknowledgement_only_advances_verified_file(self):
        self.write_playlists([])
        files = {name: {"id": name, "sha256": "previous"} for name in PREFLIGHT["FILES"]}
        (self.data / "drive.json").write_text(json.dumps({"files": files}), encoding="utf-8")
        status = PREFLIGHT["drive_status"](self.data, "song_memory.json")
        self.assertFalse(status["song_memory.json"]["changed"])
        self.assertTrue(status["playlist_memory.json"]["changed"])
        self.assertTrue(status["podcast_memory.json"]["changed"])
        self.assertEqual(PREFLIGHT["drive_status"](self.data), status)
        (self.data / "song_memory.json").write_text('{"tracks": []}\n', encoding="utf-8")
        self.assertTrue(PREFLIGHT["drive_status"](self.data)["song_memory.json"]["changed"])

    def test_duplicate_completed_playlist_uri_is_rejected(self):
        ready = {"spotify_uri": uri(1, "playlist"), "status": "complete", "items": []}
        self.write_playlists([ready, ready])
        with self.assertRaises(ValueError):
            PREFLIGHT["eligible_playlists"](self.data)

    def test_pending_deletion_is_never_scheduled(self):
        ready = {"spotify_uri": uri(1, "playlist"), "status": "complete", "items": []}
        self.write_playlists([{**ready, "pending_deletion": None},
                              {**ready, "spotify_uri": uri(2, "playlist")}])
        self.assertEqual(PREFLIGHT["eligible_playlists"](self.data), [uri(2, "playlist")])


class PlaylistDraftTests(unittest.TestCase):
    slots = staticmethod(DRAFT["draft_slots"])

    def test_songs_only_and_truncated_repeating_layout(self):
        self.assertEqual(self.slots(3, "songs_only"), ["song", "song", "song"])
        self.assertEqual(
            self.slots(5, "generic", 2), ["podcast", "song", "song", "podcast", "song"]
        )
        self.assertEqual(self.slots(1, "generic", 20), ["podcast"])

    def test_custom_back_and_fill_rest(self):
        choices = ["podcast", "podcast"]
        self.assertEqual(self.slots(4, "custom", choices=choices), choices)
        remade = self.slots(4, "custom", choices=choices[:-1] + ["fill_rest_with_songs"])
        self.assertEqual(remade, ["podcast", "song", "song", "song"])
        with self.assertRaises(ValueError):
            self.slots(4, "custom", choices=["fill_rest_with_songs"])

    def test_custom_song_batch_then_more_slots(self):
        self.assertEqual(self.slots(5, "custom", choices=["podcast", {"type": "fill_songs", "count": 2}, "podcast", "song"]),
                         ["podcast", "song", "song", "podcast", "song"])
        for count in (0, -1, 5, True, 1.5):
            with self.assertRaises(ValueError):
                self.slots(5, "custom", choices=["podcast", {"type": "fill_songs", "count": count}])
        with self.assertRaises(ValueError):
            self.slots(5, "custom", choices=[{"type": "fill_songs", "count": 1}])

    def test_invalid_counts_and_off_end_choices(self):
        for invalid in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                self.slots(invalid, "songs_only")
        with self.assertRaises(ValueError):
            self.slots(3, "generic", 0)
        with self.assertRaises(ValueError):
            self.slots(1, "custom", choices=["song", "podcast"])


class PlaylistUpdateTests(unittest.TestCase):
    def check_plan(self, current, target):
        operations = PLANNER["plan_update"](current, target)
        live = current.copy()
        for operation in operations:
            self.assertLessEqual(len(operation["uris"]), 100)
            live = PLANNER["apply_operation"](live, operation)
        self.assertEqual(live, target)
        return operations

    def test_mixed_insertions_leave_existing_episode_in_place(self):
        episode = uri(1, "episode")
        before = [uri(1), episode, uri(2), uri(3)]
        after = [uri(4), episode, uri(5), uri(6)]
        operations = self.check_plan(before, after)
        self.assertEqual(operations[0]["operation"], "add")
        self.assertNotIn(episode, operations[-1]["uris"])

    def test_removing_one_repeat_restores_the_other(self):
        episode = uri(1, "episode")
        before = [episode, uri(1), episode, episode]
        after = [episode, uri(2), uri(2, "episode"), episode]
        operations = self.check_plan(before, after)
        self.assertEqual(operations[0]["operation"], "remove")
        self.assertEqual(after.count(episode), 2)

    def test_empty_and_unchanged(self):
        self.assertEqual(self.check_plan([], []), [])
        self.assertEqual(self.check_plan([uri(1)], [uri(1)]), [])

    def test_requires_same_length_same_types_and_valid_uris(self):
        for current, target in (
            ([uri(1)], []),
            ([uri(1)], [uri(1, "episode")]),
            (["spotify:show:123"], ["spotify:show:123"]),
        ):
            with self.subTest(current=current, target=target), self.assertRaises(ValueError):
                PLANNER["plan_update"](current, target)

    def test_large_replacement_obeys_batch_limit(self):
        before = [uri(index) for index in range(205)]
        after = [uri(index) for index in range(300, 505)]
        operations = self.check_plan(before, after)
        self.assertEqual([len(operation["uris"]) for operation in operations], [100, 100, 5] * 2)

    def test_recovery_distinguishes_success_no_change_and_user_edit(self):
        before, after = [uri(1)], [uri(1), uri(2)]
        for live, expected in ((after, "applied"), (before, "before"), ([uri(3)], "conflict")):
            self.assertEqual(PLANNER["reconcile_order"](live, before, after), expected)

    def test_varied_mixed_orders_and_repetitions(self):
        randomizer = random.Random(54)
        for _ in range(300):
            types = randomizer.choices(["track", "episode"], k=randomizer.randrange(40))
            before = [uri(randomizer.randrange(8), kind) for kind in types]
            after = [uri(randomizer.randrange(8), kind) for kind in types]
            self.check_plan(before, after)


class PodcastSelectionTests(unittest.TestCase):
    select = staticmethod(EPISODES["select_episode"])

    @staticmethod
    def show(index, episodes):
        return {"spotify_uri": uri(index, "show"), "episodes": episodes}

    @staticmethod
    def episode(index, released, **metadata):
        return {"uri": uri(index, "episode"), "release_date": released, **metadata}

    def test_alternates_after_confirmed_listening(self):
        latest = self.episode(1, "2026-12-26", display={"played_ms": "1200"})
        same_show_next = self.episode(2, "2026-12-25")
        other_show_latest = self.episode(3, "2026-12-24")
        shows = [self.show(1, [latest, same_show_next]), self.show(2, [other_show_latest])]
        self.assertEqual(self.select(shows)["episode"], other_show_latest)
        result = self.select(shows, consumed_uris=[other_show_latest["uri"]])
        self.assertEqual(result["episode"], same_show_next)

    def test_prefers_latest_when_none_are_consumed(self):
        older = self.episode(1, "2026-12-24")
        latest = self.episode(2, "2026-12-26")
        shows = [self.show(1, [older]), self.show(2, [latest])]
        self.assertEqual(self.select(shows)["episode"], latest)

    def test_daily_slot_exclusions_and_unplayable_items(self):
        latest = self.episode(1, "2026-12-26")
        blocked = self.episode(2, "2026-12-25", playback={"status": "NOT_PLAYABLE"})
        candidate = self.episode(3, "2026-12-24")
        shows = [self.show(1, [latest, blocked, candidate])]
        self.assertEqual(self.select(shows, excluded_uris=[latest["uri"]])["episode"], candidate)
        self.assertIsNone(self.select(shows, excluded_uris=[latest["uri"], candidate["uri"]])["episode"])

    def test_missing_dates_and_empty_shows(self):
        undated = self.episode(1, None)
        dated = self.episode(2, "2026-12")
        result = self.select([self.show(1, [undated]), self.show(2, [dated])])
        self.assertTrue(result["release_order_uncertain"])
        self.assertIsNone(self.select([])["episode"])


class SongMemoryTests(unittest.TestCase):
    merge = staticmethod(MEMORY["merge_tracks"])
    now = "2026-12-26T12:00:00+00:00"

    def test_evicts_old_matching_categories_before_unrelated_tracks(self):
        saved = [track(index, "Rock") for index in range(499)] + [track(499, "Jazz")]
        result = self.merge(saved, [track(500, "Jazz")], self.now)
        ids = {row["spotify_uri"] for row in result}
        self.assertEqual(len(result), 500)
        self.assertIn(uri(0), ids)
        self.assertIn(uri(500), ids)
        self.assertNotIn(uri(499), ids)

    def test_no_matching_category_still_respects_cap(self):
        saved = [track(index, "Rock") for index in range(500)]
        result = self.merge(saved, [track(500, "Jazz")], self.now)
        self.assertEqual(len(result), 500)
        self.assertNotIn(uri(0), {row["spotify_uri"] for row in result})

    def test_repeated_track_retains_both_source_categories(self):
        result = self.merge([track(1, "Jazz")], [track(1, "Rock"), track(1, "Rock")], self.now)
        self.assertEqual(len(result), 1)
        self.assertEqual({entry["name"] for entry in result[0]["categories"]}, {"Jazz", "Rock"})

    def test_bad_memory_is_left_in_place(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "song_memory.json"
            path.write_text("[broken", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                MEMORY["save_memory"](path, [track(1, "Jazz")])
            self.assertEqual(path.read_text(encoding="utf-8"), "[broken")


if __name__ == "__main__":
    unittest.main()
