import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from unittest.mock import patch

from app.spotify import SpotifyError
from app.workflow import PODCASTS, ROOT, Store, add_catalog, discover, generate, identifier, refresh_record, select_podcast, select_song, source_matches, update


class AppWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name))
        demo = json.loads((ROOT / "app/demo_catalog.json").read_text(encoding="utf-8"))
        self.store.write("song", demo["tracks"])
        self.store.write("podcast", demo["podcasts"])

    def test_podcast_cache_fetches_the_next_page_after_first_slot_is_filled(self):
        show = self.store.read("podcast")[0]
        show_uri = show["spotify_uri"]
        latest = {"uri": "spotify:episode:" + "1" * 22, "name": "Latest", "release_date": "2026-01-02"}
        older = {"uri": "spotify:episode:" + "2" * 22, "name": "Older", "release_date": "2026-01-01"}
        spotify = Mock()
        spotify.api.side_effect = [
            {"items": [latest], "next": "https://api.spotify.com/v1/next-page"},
            {"items": [older], "next": None},
        ]
        cache = {}
        first = select_podcast(self.store, [show_uri], set(), spotify, cache)
        second = select_podcast(self.store, [show_uri], {first["spotify_uri"]}, spotify, cache)
        self.assertEqual(first["spotify_uri"], latest["uri"])
        self.assertEqual(second["spotify_uri"], older["uri"])
        self.assertEqual(spotify.api.call_count, 2)

    def test_resumed_update_cannot_commit_out_of_date_final_order(self):
        old = {"spotify_uri": "spotify:track:" + "1" * 22, "type": "song"}
        target = {"spotify_uri": "spotify:track:" + "2" * 22, "type": "song"}
        playlist = {
            "spotify_playlist_id": "3" * 22, "items": [old],
            "pending_update": {"items": [target], "operations": [], "next_operation": 0,
                               "before": [target["spotify_uri"]]},
        }
        self.store.upsert_playlist(playlist)
        spotify = Mock()
        spotify.playlist_uris.return_value = [old["spotify_uri"]]
        with self.assertRaisesRegex(ValueError, "final order differs"):
            refresh_record(self.store, playlist, spotify)
        saved, = self.store.read("playlist")
        self.assertEqual(saved["items"], [old])
        self.assertEqual(saved["pending_update"]["items"], [target])
        spotify.add.assert_not_called()
        spotify.remove.assert_not_called()

    def test_catalog_entries_are_upserted_with_characteristics(self):
        body = {"url": "spotify:track:0000000000000000000001", "name": "Catalog test",
                "artists": ["Test artist"], "genres": ["Indie pop"], "moods": ["Calm"], "bpm": 92}
        add_catalog(self.store, "song", body)
        add_catalog(self.store, "song", body)
        record = self.store.read("song")[-1]
        self.assertEqual(len(self.store.read("song")), 73)
        self.assertEqual(record["bpm"], 92)
        self.assertEqual({entry["name"] for entry in record["categories"]}, {"Calm", "Indie pop"})

    def save_fixture(self, id_, title, artist, sources):
        track = {
            "spotify_track_id": f"{id_:022}", "spotify_uri": f"spotify:track:{id_:022}",
            "name": title, "artists": [{"name": artist}], "sources": sources,
        }
        self.store.save_songs([track])
        return track

    @patch("app.workflow.time.sleep")
    @patch("app.workflow.choice", side_effect=lambda tracks: tracks[-1])
    def test_playlist_shortfall_uses_random_members_then_cached_recommendations(self, pick, _sleep):
        uri = "spotify:playlist:" + "a" * 22
        source = {"type": "playlist", "name": "Source", "spotify_uri": uri, "match_kind": "playlist_item"}
        members = [self.save_fixture(2000 + i, f"Member {i}", "Source artist", [source]) for i in range(30)]
        link = {"type": "similar_song", "name": "Member 0", "spotify_uri": members[0]["spotify_uri"],
                "match_kind": "similar"}
        related = [self.save_fixture(2100 + i, f"Related {i}", "Other artist", [link]) for i in range(20)]
        slot = {"source_type": "playlist", "inputs": [uri]}
        body = {"count": 50, "layout": "songs_only", "name": "Test", "slots": [slot] * 50}
        items = generate(self.store, body, lambda *_: None)["playlist"]["items"]
        self.assertEqual([item["spotify_uri"] for item in items],
                         [track["spotify_uri"] for track in reversed(members)] +
                         [track["spotify_uri"] for track in reversed(related)])
        self.assertEqual(pick.call_count, 50)

    @patch("app.workflow.choice", side_effect=lambda tracks: tracks[-1])
    def test_refresh_reuses_current_playlist_members_before_similar_songs(self, pick):
        uri = "spotify:playlist:" + "a" * 22
        source = {"type": "playlist", "name": "Source", "spotify_uri": uri, "match_kind": "playlist_item"}
        members = [self.save_fixture(4000 + i, f"Member {i}", "Artist", [source]) for i in range(2)]
        self.save_fixture(4002, "Related", "Artist", [{"type": "catalog", "name": "Saved", "match_kind": "manual"}])
        items = [{"type": "song", "name": track["name"], "spotify_uri": track["spotify_uri"],
                  "song_sources": [source]} for track in members]
        record = {"spotify_playlist_id": "z" * 22, "items": items}
        self.store.upsert_playlist(record)
        refresh_record(self.store, record, None)
        saved, = self.store.read("playlist")
        self.assertEqual([item["spotify_uri"] for item in saved["items"]],
                         [track["spotify_uri"] for track in reversed(members)])
        self.assertEqual(pick.call_count, 2)

    def test_live_playlist_membership_excludes_removed_cached_tracks(self):
        source = {"type": "playlist", "name": "Source", "spotify_uri": "spotify:playlist:" + "a" * 22,
                  "match_kind": "playlist_item"}
        removed = self.save_fixture(4500, "Removed", "Artist", [source])
        fresh_uri = "spotify:track:" + "b" * 22
        spotify = Mock()
        spotify.pages.return_value = [{"item": {"type": "track", "id": "b" * 22,
            "uri": fresh_uri, "name": "New member", "artists": []}}]
        members = discover(self.store, [source], spotify)
        selected = select_song(self.store, [source], set(), None, set(), members)
        self.assertEqual(selected["spotify_uri"], fresh_uri)
        self.assertNotIn(removed["spotify_uri"], members[source["spotify_uri"]])

    def test_live_playlist_pool_survives_catalog_trimming(self):
        source = {"type": "playlist", "name": "Source", "spotify_uri": "spotify:playlist:" + "a" * 22}
        fresh_uri = "spotify:track:" + "b" * 22
        spotify = Mock()
        spotify.pages.return_value = [{"item": {"type": "track", "id": "b" * 22,
            "uri": fresh_uri, "name": "New member", "artists": []}}]
        pool = {}
        with patch.object(self.store, "save_songs"):
            members = discover(self.store, [source], spotify, pool)
        selected = select_song(self.store, [source], set(), None, set(), members, pool)
        self.assertEqual(selected["spotify_uri"], fresh_uri)

    def test_repeated_slots_reuse_matches_and_refresh_after_catalog_write(self):
        sources = [{"type": "catalog", "name": "Saved songs"}]
        with patch("app.workflow.source_matches", wraps=source_matches) as matches:
            first = select_song(self.store, sources, set(), None, set())
            initial_calls = matches.call_count
            second = select_song(self.store, sources, {first["spotify_uri"]}, None, set())
            self.assertNotEqual(first["spotify_uri"], second["spotify_uri"])
            self.assertEqual(matches.call_count, initial_calls)
            self.save_fixture(4900, "New", "Artist", [{"type": "catalog", "name": "Saved", "match_kind": "manual"}])
            select_song(self.store, sources, set(), None, set())
            self.assertGreater(matches.call_count, initial_calls)

    def test_live_shortfall_and_library_save(self):
        uri = "spotify:playlist:" + "a" * 22
        source = {"type": "playlist", "name": "Source", "spotify_uri": uri, "match_kind": "playlist_item"}
        seed = self.save_fixture(3000, "Seed", "Exact artist", [source])
        cached = self.save_fixture(3001, "Cached", "Exact artist",
                                   [{"type": "catalog", "name": "Saved", "match_kind": "manual"}])
        fresh = {"name": "New", "id": "b" * 22, "uri": "spotify:track:" + "b" * 22, "artists": []}
        slot = {"source_type": "playlist", "inputs": [uri]}
        body = {"count": 3, "layout": "songs_only", "name": "Test", "slots": [slot] * 3}
        spotify = Mock()
        order = [seed["spotify_uri"], cached["spotify_uri"], fresh["uri"]]
        spotify.playlist_uris.side_effect = [[], order]
        spotify.pages.return_value = []
        spotify.api.side_effect = [{"tracks": [fresh]}, {"id": "c" * 22}, {}]
        record = generate(self.store, body, lambda *_: None, spotify)["playlist"]
        spotify.add.assert_called_once_with("c" * 22, order)
        spotify.api.assert_called_with("me/library", method="PUT", uris="spotify:playlist:" + "c" * 22)
        self.assertTrue(record["library_saved"])

    def test_library_failure_preserves_verified_count(self):
        spotify = Mock()
        spotify.api.side_effect = [{"id": "c" * 22}, SpotifyError("Save failed")]
        spotify.playlist_uris.side_effect = [[], [self.store.read("song")[0]["spotify_uri"]]]
        body = {"count": 1, "layout": "songs_only", "name": "Test", "slots": [{}]}
        with self.assertRaisesRegex(ValueError, "Save failed"):
            generate(self.store, body, lambda *_: None, spotify)
        record = self.store.read("playlist")[-1]
        self.assertEqual(record["status"], "in_progress")
        self.assertEqual(record["confirmed_item_count"], 1)
        self.assertFalse(record["library_saved"])

    def test_artist_only_requires_a_credit_even_when_similarity_source_matches(self):
        related_source = {"type": "similar_artist", "name": "Test Artist", "match_kind": "similar"}
        self.save_fixture(1001, "Adjacent song", "Other Artist", [related_source])
        direct = self.save_fixture(1002, "Direct song", "Test Artist", [related_source])
        body = {"count": 1, "layout": "songs_only", "name": "Artist-only",
                "slots": [{"source_type": "artist", "inputs": ["Test Artist"]}]}
        result = generate(self.store, body, lambda *_: None)
        self.assertEqual(result["playlist"]["items"][0]["spotify_uri"], direct["spotify_uri"])

    @patch("app.workflow.time.sleep")
    @patch("app.workflow.choice", side_effect=lambda tracks: tracks[-1])
    def test_fifty_song_playlist_keeps_three_seeds_in_input_order(self, pick, _sleep):
        manual = {"type": "catalog", "name": "Saved songs", "match_kind": "manual"}
        seeds = [self.save_fixture(1100 + index, f"Seed {index}", "Test Artist", [manual])
                 for index in range(3)]
        seed_uri = seeds[2]["spotify_uri"]
        related = {"type": "similar_song", "name": "Seed 2", "spotify_uri": seed_uri, "match_kind": "similar"}
        for index in range(47):
            self.save_fixture(1200 + index, f"Related {index}", "Other Artist", [related])
        slot = {"source_type": "similar_song", "inputs": [seed_uri, "Seed 0 — Test Artist", "Seed 1"]}
        result = generate(self.store, {"count": 50, "layout": "songs_only", "name": "Seed order",
                                       "slots": [slot] * 50}, lambda *_: None)
        items = result["playlist"]["items"]
        self.assertEqual([item["name"] for item in items[:4]], ["Seed 2", "Seed 0", "Seed 1", "Related 46"])
        self.assertEqual(len({item["spotify_uri"] for item in items}), 50)
        self.assertEqual(pick.call_count, 47)

    @patch("app.workflow.time.sleep")
    def test_seed_order_preserves_podcast_positions(self, _sleep):
        manual = {"type": "catalog", "name": "Saved songs", "match_kind": "manual"}
        self.save_fixture(1041, "First seed", "Artist A", [manual])
        self.save_fixture(1042, "Second seed", "Artist A", [manual])
        slot = {"source_type": "similar_song", "inputs": ["Second seed", "First seed"]}
        result = generate(self.store, {
            "count": 3, "layout": "generic", "gap": 2, "name": "Mixed seeds",
            "slots": [{"shows": ["spotify:show:s000000000000000000000"]}, slot, slot],
        }, lambda *_: None)
        items = result["playlist"]["items"]
        self.assertEqual([item["type"] for item in items], ["podcast", "song", "song"])
        self.assertEqual([item["name"] for item in items[1:]], ["Second seed", "First seed"])

    def test_more_seeds_than_song_slots_blocks_creation(self):
        manual = {"type": "catalog", "name": "Saved songs", "match_kind": "manual"}
        self.save_fixture(1051, "Test seed A", "Artist A", [manual])
        self.save_fixture(1052, "Test seed B", "Artist A", [manual])
        before = self.store.read("playlist")
        body = {"count": 1, "layout": "songs_only", "name": "Too short",
                "slots": [{"source_type": "similar_song", "inputs": ["Test seed A", "Test seed B"]}]}
        with self.assertRaisesRegex(ValueError, "more distinct seed songs"):
            generate(self.store, body, lambda *_: None)
        self.assertEqual(self.store.read("playlist"), before)

    def test_scanners_can_create_missing_memory_directory(self):
        with TemporaryDirectory() as directory:
            from app.workflow import SONGS

            folder = Path(directory) / "data"
            song_path = folder / "song_memory.json"
            self.assertEqual(SONGS["save_memory"](song_path, []), 0)
            self.assertTrue(song_path.is_file())
            podcast_path = folder / "nested" / "podcast_memory.json"
            self.assertEqual(PODCASTS["save_memory"](podcast_path, []), 0)
            self.assertTrue(podcast_path.is_file())

    def test_podcast_cap_and_duplicate_show(self):
        def record(index):
            id_ = f"{index:022}"
            return {"spotify_show_id": id_, "spotify_uri": f"spotify:show:{id_}", "name": f"Show {index}"}

        merge = PODCASTS["merge_podcasts"]
        before = [record(index) for index in range(50)]
        result = merge(before, [record(1), record(50), record(50)])
        self.assertEqual(len(result), 50)
        self.assertNotIn(record(0), result)
        self.assertEqual(result.count(record(50)), 1)

    def test_rejects_non_spotify_links(self):
        with self.assertRaises(ValueError):
            identifier("https://example.org/track/0000000000000000000001", "track")

    def test_playlist_generation_and_refresh_in_demo_memory(self):
        progress = []
        report = lambda value, _: progress.append(value)
        response = generate(self.store, {
            "count": 2, "layout": "songs_only", "name": "Test playlist",
            "slots": [{"source_type": "catalog"}, {"source_type": "catalog"}],
        }, report)
        original = response["playlist"]
        result = update(self.store, report)
        refreshed = self.store.read("playlist")[-1]
        self.assertEqual(len(result["changed"]) + len(result["unchanged"]), 1)
        self.assertEqual(len({item["spotify_uri"] for item in refreshed["items"]}), 2)
        self.assertEqual(refreshed["confirmed_item_count"], 2)
        self.assertEqual(progress[-1], 100)


if __name__ == "__main__":
    unittest.main()
