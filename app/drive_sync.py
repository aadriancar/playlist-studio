"""Synchronize the live memory files with their existing Google Drive IDs."""

import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


FILES = {"playlist": "playlists", "song": "tracks", "podcast": "podcasts"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def replace_bytes(path, data, *, expected=None):
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(data)
            out.close()
            if expected is not None and path.read_bytes() != expected:
                raise ValueError(f"{path.name} changed during the write. Reload before continuing.")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


class DriveSync:
    def __init__(self, directory):
        self.directory = directory
        self.manifest = directory / "drive.json"
        self.token = os.environ.get("GOOGLE_DRIVE_ACCESS_TOKEN")
        self.refresh = os.environ.get("GOOGLE_DRIVE_REFRESH_TOKEN")
        if not self.token and not self.refresh:
            raise ValueError("Configure Google Drive credentials before using live memory.")
        if self.refresh:
            if not all(os.environ.get(k) for k in ("GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET")):
                raise ValueError("Configure the Google Drive OAuth client credentials.")
            payload = urlencode({"grant_type": "refresh_token", "refresh_token": self.refresh,
                                 "client_id": os.environ["GOOGLE_DRIVE_CLIENT_ID"],
                                 "client_secret": os.environ["GOOGLE_DRIVE_CLIENT_SECRET"]}).encode()
            try:
                with urlopen(Request("https://oauth2.googleapis.com/token", data=payload), timeout=30) as response:
                    self.token = json.load(response)["access_token"]
            except (OSError, ValueError, KeyError) as error:
                raise ValueError("Could not refresh Google Drive credentials.") from error

    def request(self, file_id, data=None, etag=None):
        base = "https://www.googleapis.com/"
        url = (base + "drive/v3/files/" + file_id + "?alt=media" if data is None else
               base + "upload/drive/v3/files/" + file_id + "?uploadType=media")
        headers = {"Authorization": "Bearer " + self.token}
        if data is not None:
            headers["Content-Type"] = "application/json"
            if etag:
                headers["If-Match"] = etag
        try:
            with urlopen(Request(url, data=data, headers=headers, method="GET" if data is None else "PATCH"), timeout=30) as response:
                return response.read(), response.headers.get("ETag")
        except (HTTPError, URLError, OSError) as error:
            raise ValueError("Google Drive sync failed. Local changes are preserved.") from error

    def metadata(self, file_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", file_id):
            raise ValueError("Invalid Drive file ID.")
        fields = "id,name,mimeType,ownedByMe,shared,trashed,parents"
        url = f"https://www.googleapis.com/drive/v3/files/{file_id}?" + urlencode({"fields": fields})
        try:
            with urlopen(Request(url, headers={"Authorization": "Bearer " + self.token}), timeout=30) as response:
                return json.load(response)
        except (OSError, ValueError) as error:
            raise ValueError("Could not verify private Drive metadata. Sync stopped.") from error

    def validate_private_file(self, file_id, name):
        item = self.metadata(file_id)
        if (not isinstance(item, dict) or item.get("id") != file_id or item.get("name") != name
                or item.get("ownedByMe") is not True or item.get("shared") is not False
                or item.get("trashed") is not False or item.get("mimeType") != "application/json"):
            raise ValueError(f"Drive file {name} is not a verified private, owned JSON file.")
        parents = item.get("parents")
        if not isinstance(parents, list) or len(parents) != 1 or not isinstance(parents[0], str):
            raise ValueError(f"Could not verify the private Drive folder for {name}.")
        folder = self.metadata(parents[0])
        if (not isinstance(folder, dict) or folder.get("id") != parents[0] or folder.get("mimeType") != "application/vnd.google-apps.folder"
                or folder.get("ownedByMe") is not True or folder.get("shared") is not False
                or folder.get("trashed") is not False):
            raise ValueError(f"The Drive folder for {name} is not verified private and owned.")
        return parents[0]

    def validate_all(self):
        parents = {self.validate_private_file(entry["id"], name) for name, entry in self.entries().items()}
        if len(parents) != 1:
            raise ValueError("All memory files must belong to the same private Drive folder.")

    def entries(self):
        try:
            entries = json.loads(self.manifest.read_text(encoding="utf-8"))["files"]
            names = {f"{kind}_memory.json" for kind in FILES}
            if set(entries) != names or len({e["id"] for e in entries.values()}) != len(names):
                raise ValueError("Invalid Drive memory manifest.")
            if any(not isinstance(e.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9_-]+", e["id"])
                   or not isinstance(e.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", e["sha256"])
                   for e in entries.values()):
                raise ValueError("Invalid Drive file ID or checksum.")
            return entries
        except (OSError, KeyError, TypeError) as error:
            raise ValueError("A valid private Drive manifest is required.") from error

    def acknowledge(self, name, checksum):
        config = json.loads(self.manifest.read_text(encoding="utf-8"))
        config["files"][name]["sha256"] = checksum
        replace_bytes(self.manifest, (json.dumps(config, indent=2) + "\n").encode())

    def reconcile(self, kind, *, publish=False):
        name = f"{kind}_memory.json"
        entry = self.entries()[name]
        self.validate_private_file(entry["id"], name)
        path = self.directory / name
        local = path.read_bytes()
        remote, etag = self.request(entry["id"])
        try:
            if not isinstance(json.loads(local).get(FILES[kind]), list):
                raise ValueError("Invalid local memory structure.")
            if not isinstance(json.loads(remote).get(FILES[kind]), list):
                raise ValueError("Invalid Drive memory structure.")
        except (AttributeError, TypeError, ValueError) as error:
            raise ValueError(f"Invalid local or Drive file {name}.") from error
        left, right, baseline = digest(local), digest(remote), entry["sha256"]
        if left == right:
            self.acknowledge(name, left)
        elif right == baseline:
            if publish:
                if not etag:
                    raise ValueError(f"Drive supplied no version check for {name}. Local changes are preserved.")
                self.request(entry["id"], local, etag)
                readback, _ = self.request(entry["id"])
                if digest(readback) != left:
                    raise ValueError(f"Drive readback failed for {name}. Local changes are preserved.")
                self.acknowledge(name, left)
        elif left == baseline and not publish:
            if path.read_bytes() != local:
                raise ValueError(f"Local {name} changed during sync. Retry after checking the file.")
            replace_bytes(path, remote)
            self.acknowledge(name, right)
        else:
            raise ValueError(f"Local and Drive copies differ for {name}. Reconcile them before continuing.")
