import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.drive_sync import DriveSync, digest


class DriveSyncTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.original = b'{"playlists": []}\n'
        (self.directory / "playlist_memory.json").write_bytes(self.original)
        entries = {f"{kind}_memory.json": {"id": kind, "sha256": digest(self.original)}
                   for kind in ("playlist", "song", "podcast")}
        (self.directory / "drive.json").write_text(json.dumps({"files": entries}))
        with patch.dict("os.environ", {"GOOGLE_DRIVE_ACCESS_TOKEN": "test", "GOOGLE_DRIVE_REFRESH_TOKEN": ""}):
            self.sync = DriveSync(self.directory)
        validation = patch.object(self.sync, "validate_private_file")
        self.validate = validation.start()
        self.addCleanup(validation.stop)

    def test_publish_verifies_before_acknowledging(self):
        changed = b'{"playlists": [{}]}\n'
        (self.directory / "playlist_memory.json").write_bytes(changed)
        with patch.object(self.sync, "request", side_effect=[(self.original, "tag"), (b"", None), (changed, None)]) as request:
            self.sync.reconcile("playlist", publish=True)
        request.assert_any_call("playlist", changed, "tag")
        self.assertEqual(self.sync.entries()["playlist_memory.json"]["sha256"], digest(changed))

    def test_conflicting_changes_are_preserved(self):
        local = b'{"playlists": [1]}'
        (self.directory / "playlist_memory.json").write_bytes(local)
        with patch.object(self.sync, "request", return_value=(b'{"playlists": [2]}', None)) as request:
            with self.assertRaisesRegex(ValueError, "Reconcile"):
                self.sync.reconcile("playlist", publish=True)
        self.assertEqual(request.call_count, 1)
        self.assertEqual((self.directory / "playlist_memory.json").read_bytes(), local)

    def test_remote_only_change_is_restored_and_acknowledged(self):
        remote = b'{"playlists": [{}]}\n'
        with patch.object(self.sync, "request", return_value=(remote, "tag")) as request:
            self.sync.reconcile("playlist")
        self.assertEqual(request.call_count, 1)
        self.assertEqual((self.directory / "playlist_memory.json").read_bytes(), remote)
        self.assertEqual(self.sync.entries()["playlist_memory.json"]["sha256"], digest(remote))

    def test_missing_version_check_prevents_overwrite(self):
        local = b'{"playlists": [{}]}'
        (self.directory / "playlist_memory.json").write_bytes(local)
        with patch.object(self.sync, "request", return_value=(self.original, None)) as request:
            with self.assertRaisesRegex(ValueError, "version check"):
                self.sync.reconcile("playlist", publish=True)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(self.sync.entries()["playlist_memory.json"]["sha256"], digest(self.original))

    def test_failed_readback_does_not_advance_baseline(self):
        local = b'{"playlists": [{}]}'
        (self.directory / "playlist_memory.json").write_bytes(local)
        with patch.object(self.sync, "request", side_effect=[(self.original, "tag"), (b"", None), (self.original, "tag")]):
            with self.assertRaisesRegex(ValueError, "readback"):
                self.sync.reconcile("playlist", publish=True)
        self.assertEqual(self.sync.entries()["playlist_memory.json"]["sha256"], digest(self.original))
        self.assertEqual((self.directory / "playlist_memory.json").read_bytes(), local)

    def test_uncertain_upload_can_be_acknowledged_on_matching_readback(self):
        local = b'{"playlists": [{}]}'
        (self.directory / "playlist_memory.json").write_bytes(local)
        with patch.object(self.sync, "request", return_value=(local, "tag")) as request:
            self.sync.reconcile("playlist", publish=True)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(self.sync.entries()["playlist_memory.json"]["sha256"], digest(local))

    def test_invalid_remote_and_manifest_never_upload(self):
        with patch.object(self.sync, "request", return_value=(b'not json', "tag")) as request:
            with self.assertRaisesRegex(ValueError, "Invalid local or Drive"):
                self.sync.reconcile("playlist", publish=True)
        self.assertEqual(request.call_count, 1)
        manifest = json.loads(self.sync.manifest.read_text())
        manifest["files"]["playlist_memory.json"]["id"] = "../other"
        self.sync.manifest.write_text(json.dumps(manifest))
        with patch.object(self.sync, "request") as request:
            with self.assertRaisesRegex(ValueError, "ID or checksum"):
                self.sync.reconcile("playlist", publish=True)
            request.assert_not_called()

    def test_missing_credentials_are_rejected(self):
        with patch.dict("os.environ", {"GOOGLE_DRIVE_ACCESS_TOKEN": "", "GOOGLE_DRIVE_REFRESH_TOKEN": ""}):
            with self.assertRaisesRegex(ValueError, "credentials"):
                DriveSync(self.directory)

    def test_private_metadata_is_required_before_media_access(self):
        self.validate.side_effect = ValueError("not private")
        with patch.object(self.sync, "request") as request:
            with self.assertRaisesRegex(ValueError, "not private"):
                self.sync.reconcile("playlist", publish=True)
        request.assert_not_called()

    def test_file_and_folder_metadata_must_be_private_and_owned(self):
        file = {"id": "playlist", "name": "playlist_memory.json", "mimeType": "application/json",
                "ownedByMe": True, "shared": False, "trashed": False, "parents": ["folder"]}
        folder = {"id": "folder", "mimeType": "application/vnd.google-apps.folder",
                  "ownedByMe": True, "shared": False, "trashed": False}
        with patch.object(self.sync, "metadata", side_effect=[file, folder]):
            DriveSync.validate_private_file(self.sync, "playlist", "playlist_memory.json")
        for changed_file in ({"shared": True}, {"ownedByMe": False}, {"trashed": True},
                             {"name": "other.json"}, {"parents": []}, {"mimeType": "text/plain"}):
            with self.subTest(changed_file=changed_file):
                with patch.object(self.sync, "metadata", return_value={**file, **changed_file}):
                    with self.assertRaises(ValueError):
                        DriveSync.validate_private_file(self.sync, "playlist", "playlist_memory.json")

        for changed_folder in ({"shared": True}, {"ownedByMe": False}, {"trashed": True},
                               {"id": "different"}, {"mimeType": "text/plain"}):
            with self.subTest(changed_folder=changed_folder):
                with patch.object(self.sync, "metadata", side_effect=[file, {**folder, **changed_folder}]):
                    with self.assertRaises(ValueError):
                        DriveSync.validate_private_file(self.sync, "playlist", "playlist_memory.json")

    def test_memory_files_must_share_one_private_folder(self):
        self.validate.side_effect = ["folder-one", "folder-one", "folder-two"]
        with self.assertRaisesRegex(ValueError, "same private Drive folder"):
            self.sync.validate_all()

    def test_upload_with_lost_readback_recovers_without_second_upload(self):
        local = b'{"playlists": [{}]}\n'
        (self.directory / "playlist_memory.json").write_bytes(local)
        with patch.object(self.sync, "request", side_effect=[
            (self.original, "tag"), (b"", None), ValueError("readback unavailable")
        ]):
            with self.assertRaisesRegex(ValueError, "readback unavailable"):
                self.sync.reconcile("playlist", publish=True)
        self.assertEqual(self.sync.entries()["playlist_memory.json"]["sha256"], digest(self.original))
        with patch.object(self.sync, "request", return_value=(local, "new-tag")) as request:
            self.sync.reconcile("playlist", publish=True)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(self.sync.entries()["playlist_memory.json"]["sha256"], digest(local))
