import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from app.playlist_deletion import delete_playlist, eligible
from app.playlist_deletion import finish, prepare
from app.drive_sync import replace_bytes
from app.workflow import Store, update


PLAYLIST_ID = "a" * 22
URI = "spotify:playlist:" + PLAYLIST_ID


class PlaylistDeletionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.store = Store(self.directory)
        self.record = {
            "spotify_playlist_id": PLAYLIST_ID, "spotify_uri": URI,
            "name": "Morning Mix", "created_by": "playlist-studio",
            "status": "complete", "items": [],
        }
        self.other = {**self.record, "spotify_playlist_id": "b" * 22,
                      "spotify_uri": "spotify:playlist:" + "b" * 22, "name": "Other"}
        self.store.write("playlist", [self.record, self.other])
        self.spotify = Mock()
        self.saved = True

        def api(path, **kwargs):
            if path == "me":
                return {"id": "owner"}
            if path == f"playlists/{PLAYLIST_ID}":
                return {"id": PLAYLIST_ID, "owner": {"id": "owner"}}
            if path == "me/library/contains":
                self.assertEqual(kwargs["uris"], URI)
                return [self.saved]
            if path == "me/library" and kwargs["method"] == "DELETE":
                self.assertEqual(kwargs["uris"], URI)
                self.saved = False
                return {}
            self.fail(f"Unexpected Spotify request {path}")

        self.spotify.api.side_effect = api

    def test_live_removes_only_selected_record(self):
        catalogs = [self.store.path(kind).read_bytes() for kind in ("song", "podcast")]
        result = delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertIn("Spotify", result["message"])
        self.assertFalse(self.saved)
        self.assertEqual(self.store.read("playlist"), [self.other])
        self.assertEqual(catalogs, [self.store.path(kind).read_bytes() for kind in ("song", "podcast")])

    def test_uncertain_spotify_response_resumes_without_second_delete(self):
        original = self.spotify.api.side_effect

        def uncertain(path, **kwargs):
            result = original(path, **kwargs)
            if path == "me/library":
                raise ValueError("Timeout")
            return result

        self.spotify.api.side_effect = uncertain
        with self.assertRaisesRegex(ValueError, "Timeout"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertIn("pending_deletion", self.store.read("playlist")[0])
        self.spotify.api.side_effect = original
        delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        deletes = [call for call in self.spotify.api.call_args_list if call.args[0] == "me/library"]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(self.store.read("playlist"), [self.other])

    def test_wrong_owner_and_non_studio_records_are_rejected(self):
        self.spotify.api.side_effect = lambda path, **_: (
            {"id": "someone-else"} if path == "me" else {"id": PLAYLIST_ID, "owner": {"id": "owner"}})
        with self.assertRaisesRegex(ValueError, "owned"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertEqual(self.store.read("playlist"), [self.record, self.other])
        for changes in ({"test_fixture": True}, {"created_by": "other"},
                        {"spotify_uri": "spotify:playlist:" + "b" * 22}, {"demo": True}):
            self.assertFalse(eligible({**self.record, **changes}, demo=False))

    def test_drive_failure_before_spotify_and_after_local_removal(self):
        drive = Mock()
        self.store.drive = drive
        drive.reconcile.side_effect = ValueError("offline")
        with self.assertRaisesRegex(ValueError, "playlist_memory.json"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertTrue(self.saved)
        self.assertIn("pending_deletion", self.store.read("playlist")[0])
        drive.reconcile.side_effect = None
        original = self.spotify.api.side_effect

        def fail_final(path, **kwargs):
            result = original(path, **kwargs)
            if path == "me/library" and kwargs.get("method") == "DELETE":
                drive.reconcile.side_effect = ValueError("offline")
            return result

        self.spotify.api.side_effect = fail_final
        with self.assertRaisesRegex(ValueError, "could not be confirmed on Drive"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertFalse(self.saved)
        self.assertEqual(self.store.read("playlist"), [self.other])
        drive.reconcile.side_effect = None
        self.store.publish("playlist")
        drive.reconcile.assert_called_with("playlist", publish=True)

    def test_pending_delete_is_skipped_by_refresh(self):
        self.store.write("playlist", [{**self.record, "pending_deletion": {"account_id": "owner"}}])
        result = update(self.store, lambda *_: None, self.spotify)
        self.assertIn("No playlists", result["message"])
        self.spotify.api.assert_not_called()

    def test_demo_delete_never_calls_spotify(self):
        self.store.write("playlist", [{**self.record, "demo": True}, self.other])
        with self.assertRaisesRegex(ValueError, "eligible"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        delete_playlist(self.store, PLAYLIST_ID)
        self.assertEqual(self.store.read("playlist"), [self.other])
        self.spotify.api.assert_not_called()

    def test_duplicate_ids_cannot_be_deleted(self):
        self.store.write("playlist", [self.record, self.record])
        with self.assertRaisesRegex(ValueError, "eligible"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.spotify.api.assert_not_called()

    def test_malformed_pending_records_never_mutate_spotify(self):
        for pending in (None, {}, "owner", {"account_id": None}, {"account_id": "other"}):
            with self.subTest(pending=pending):
                record = {**self.record, "pending_deletion": pending}
                self.store.write("playlist", [record, self.other])
                self.spotify.api.reset_mock()
                with self.assertRaises(ValueError):
                    delete_playlist(self.store, PLAYLIST_ID, self.spotify)
                self.assertEqual(self.store.read("playlist"), [record, self.other])
                self.assertFalse(any(call.args[0] == "me/library"
                                     for call in self.spotify.api.call_args_list))

    def test_resumed_delete_rechecks_owner_before_mutation(self):
        record = {**self.record, "pending_deletion": {"account_id": "owner"}}
        self.store.write("playlist", [record, self.other])
        original = self.spotify.api.side_effect

        def changed_owner(path, **kwargs):
            if path == f"playlists/{PLAYLIST_ID}":
                return {"id": PLAYLIST_ID, "owner": {"id": "other"}}
            return original(path, **kwargs)

        self.spotify.api.side_effect = changed_owner
        with self.assertRaisesRegex(ValueError, "owned"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertTrue(self.saved)
        self.assertEqual(self.store.read("playlist"), [record, self.other])

    def test_unconfirmed_library_status_preserves_pending_record(self):
        original = self.spotify.api.side_effect

        def invalid_status(path, **kwargs):
            return [None] if path == "me/library/contains" else original(path, **kwargs)

        self.spotify.api.side_effect = invalid_status
        with self.assertRaisesRegex(ValueError, "library status"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertTrue(self.saved)
        self.assertIn("pending_deletion", self.store.read("playlist")[0])

    def test_mismatched_spotify_id_cannot_be_removed(self):
        original = self.spotify.api.side_effect

        def wrong_id(path, **kwargs):
            if path == f"playlists/{PLAYLIST_ID}":
                return {"id": "b" * 22, "owner": {"id": "owner"}}
            return original(path, **kwargs)

        self.spotify.api.side_effect = wrong_id
        with self.assertRaisesRegex(ValueError, "owned"):
            delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertTrue(self.saved)
        self.assertEqual(self.store.read("playlist"), [self.record, self.other])

    def test_unrelated_top_level_memory_fields_survive(self):
        path = self.store.path("playlist")
        data = json.loads(path.read_text())
        data["schema_version"] = 2
        path.write_text(json.dumps(data))
        delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertEqual(json.loads(path.read_text())["schema_version"], 2)

    def test_invalid_memory_and_missing_name_are_rejected(self):
        for rows in ([None, self.record], [{**self.record, "name": None}], [{**self.record, "name": " "}]):
            with self.subTest(rows=rows):
                self.store.write("playlist", rows)
                with self.assertRaises(ValueError):
                    delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.spotify.api.assert_not_called()

    def test_stale_refresh_cannot_overwrite_or_resurrect_deleted_record(self):
        stale = self.store.read("playlist")[0]
        prepare(self.store, PLAYLIST_ID, demo=False, account_id="owner")
        with self.assertRaisesRegex(ValueError, "pending deletion"):
            self.store.upsert_playlist(stale, require_existing=True)
        finish(self.store, PLAYLIST_ID, demo=False, account_id="owner")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.store.upsert_playlist(stale, require_existing=True)
        self.assertEqual(self.store.read("playlist"), [self.other])

    def test_changed_memory_is_not_overwritten(self):
        previous = self.store.read("playlist")
        changed = [self.record, self.other, {**self.other, "spotify_playlist_id": "c" * 22}]
        self.store.write("playlist", changed)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.store.write("playlist", [], expected_rows=previous)
        path = self.store.path("playlist")
        with self.assertRaisesRegex(ValueError, "changed"):
            replace_bytes(path, b"{}", expected=b"old bytes")
        self.assertEqual(self.store.read("playlist"), changed)

    def test_prepare_rejects_a_changed_selected_record(self):
        original_upsert = self.store.upsert_playlist

        def concurrent_edit(record, **kwargs):
            self.store.write("playlist", [{**self.record, "name": "Edited"}, self.other])
            return original_upsert(record, **kwargs)

        with patch.object(self.store, "upsert_playlist", side_effect=concurrent_edit):
            with self.assertRaisesRegex(ValueError, "changed"):
                delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertEqual(self.store.read("playlist")[0]["name"], "Edited")
        self.assertTrue(self.saved)

    def test_deletion_supersedes_pending_update(self):
        self.store.write("playlist", [{**self.record, "pending_update": {"next_operation": 1}}, self.other])
        delete_playlist(self.store, PLAYLIST_ID, self.spotify)
        self.assertEqual(self.store.read("playlist"), [self.other])

    def test_skill_script_requires_confirmation_and_preserves_other_records(self):
        script = Path(__file__).resolve().parents[1] / "skills/playlist-deleter/scripts/playlist_memory.py"

        def run(*args):
            return subprocess.run([sys.executable, "-B", str(script), *args, "--data-dir", str(self.directory)],
                                  capture_output=True, text=True, check=False)

        listing = run("list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertEqual(len(json.loads(listing.stdout)), 2)
        prepared = run("prepare", "--id", PLAYLIST_ID, "--account-id", "owner")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        denied = run("finish", "--id", PLAYLIST_ID, "--account-id", "owner")
        self.assertNotEqual(denied.returncode, 0)
        wrong_account = run("finish", "--id", PLAYLIST_ID, "--account-id", "other", "--confirmed-not-saved")
        self.assertNotEqual(wrong_account.returncode, 0)
        finished = run("finish", "--id", PLAYLIST_ID, "--account-id", "owner", "--confirmed-not-saved")
        self.assertEqual(finished.returncode, 0, finished.stderr)
        self.assertEqual(self.store.read("playlist"), [self.other])

    def test_opening_live_store_reconciles_and_publishes_interrupted_write(self):
        with patch("app.workflow.DriveSync") as drive:
            Store(self.directory, sync_drive=True)
        self.assertEqual(drive.return_value.reconcile.call_count, 6)
        for kind in ("playlist", "song", "podcast"):
            drive.return_value.reconcile.assert_any_call(kind, publish=True)
