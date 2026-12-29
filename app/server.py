"""Run the Playlist Studio web app with Python's standard library."""

import argparse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, urlsplit

from .schedules import TIMEZONES, configure, load_schedule, public_schedule, run_due
from .drive_sync import DriveSync, FILES
from .playlist_deletion import delete_playlist
from .spotify import CLIENT_ID, CLIENT_SECRET, REDIRECT_URI, Spotify, connect_url, exchange
from .workflow import ROOT, Store, add_catalog, generate, update


STATIC = Path(__file__).with_name("static")
STATE = Path(os.environ.get("PLAYLIST_STUDIO_STATE", ROOT / ".app-state"))
SESSIONS = {}
JOBS = {}
MUTATION = Lock()
CONFIGURED = bool(CLIENT_ID and CLIENT_SECRET)
LIVE_SCHEDULE = STATE / "live-updater.json"
LIVE_DATA = Path(os.environ.get("PLAYLIST_STUDIO_DATA", ROOT / "data"))


def schedule_path(token, live):
    return LIVE_SCHEDULE if live else STATE / token / "update-schedule.json"


def run_scheduler(stop):
    while not stop.is_set():
        for path in [LIVE_SCHEDULE, *STATE.glob("*/update-schedule.json")]:
            if stop.is_set():
                return
            try:
                with MUTATION:
                    def perform(schedule):
                        if path == LIVE_SCHEDULE:
                            if not CONFIGURED or not schedule.get("token", {}).get("refresh_token"):
                                raise ValueError("Reconnect Spotify and save the automatic schedule.")
                            return update(Store(LIVE_DATA, sync_drive=True), lambda *_: None, Spotify(schedule))
                        return update(Store(path.parent), lambda *_: None)

                    run_due(path, perform)
            except (OSError, ValueError):
                print(f"Could not read or save updater schedule: {path.name}", flush=True)
        stop.wait(10)


def run_drive_sync(stop):
    """Publish changes made outside the server while the live server is running."""
    last_error = None
    while not stop.is_set():
        try:
            with MUTATION:
                sync = DriveSync(LIVE_DATA)
                sync.validate_all()
                for kind in FILES:
                    sync.reconcile(kind)
                    sync.reconcile(kind, publish=True)
            last_error = None
        except (OSError, ValueError, KeyError) as error:
            if str(error) != last_error:
                print(f"Drive sync paused: {error}", flush=True)
                last_error = str(error)
        stop.wait(30)


class Handler(BaseHTTPRequestHandler):
    def session(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        token = cookie["studio"].value if "studio" in cookie else ""
        if not re.fullmatch(r"[a-f0-9]{48}", token):
            token = secrets.token_hex(24)
            self.new_session = token
        return token, SESSIONS.setdefault(token, {})

    def store(self, token, session):
        if session.get("token"):
            with MUTATION:
                return Store(LIVE_DATA, sync_drive=True), Spotify(session)
        return Store(STATE / token, seed=True), None

    def respond(self, status, content=b"", mime="application/json", location=None):
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        if getattr(self, "new_session", None):
            self.send_header("Set-Cookie", f"studio={self.new_session}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000" + (
                "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" or
                (CONFIGURED and REDIRECT_URI.startswith("https://")) else ""
            ))
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(content)

    def reply(self, payload, status=200):
        self.respond(status, json.dumps(payload, ensure_ascii=False).encode())

    def do_GET(self):
        parsed = urlsplit(self.path)
        token, session = self.session()
        path = parsed.path
        try:
            if path == "/auth/connect":
                if not CONFIGURED:
                    self.respond(303, location="/?auth=setup")
                    return
                session["state"] = secrets.token_urlsafe(24)
                self.respond(303, location=connect_url(session["state"]))
            elif path == "/auth/callback":
                query = parse_qs(parsed.query)
                state = session.pop("state", None)
                if not state or query.get("state") != [state] or not query.get("code"):
                    self.respond(303, location="/?auth=failed")
                    return
                try:
                    session["token"] = exchange(grant_type="authorization_code",
                                                code=query["code"][0], redirect_uri=REDIRECT_URI)
                except ValueError:
                    self.respond(303, location="/?auth=failed")
                    return
                self.respond(303, location="/?auth=connected")
            elif path == "/api/state":
                store, spotify = self.store(token, session)
                self.reply({"live": spotify is not None, "configured": CONFIGURED,
                            "tracks": store.read("song"), "podcasts": store.read("podcast"),
                            "playlists": store.read("playlist")})
            elif path == "/api/schedule":
                schedule = load_schedule(schedule_path(token, bool(session.get("token"))))
                self.reply({"schedule": public_schedule(schedule), "timezones": TIMEZONES})
            elif path.startswith("/api/jobs/"):
                job = JOBS.get(path.rsplit("/", 1)[-1])
                if not job or job["owner"] != token:
                    self.reply({"error": "This run could not be found."}, 404)
                    return
                self.reply({key: value for key, value in job.copy().items() if key != "owner"})
            elif path in {"/", "/app.js", "/app.css", "/manifest.webmanifest", "/icon.svg", "/icon.png", "/sw.js"}:
                file = STATIC / ("index.html" if path == "/" else path[1:])
                mime = "application/manifest+json" if file.suffix == ".webmanifest" else mimetypes.guess_type(file)[0]
                self.respond(200, file.read_bytes(), mime or "application/octet-stream")
            else:
                self.reply({"error": "Page not found."}, 404)
        except ValueError as error:
            self.reply({"error": str(error)}, 400)
        except OSError:
            self.reply({"error": "The local app could not read the requested data."}, 500)

    def do_POST(self):
        token, session = self.session()
        if self.headers.get("Sec-Fetch-Site") == "cross-site" or self.headers.get_content_type() != "application/json":
            self.reply({"error": "This request must come from Playlist Studio."}, 403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 100_000:
                self.reply({"error": "The request is empty or too large."}, 413)
                return
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            if self.path == "/api/disconnect":
                with MUTATION:
                    if session.get("token"):
                        current = load_schedule(LIVE_SCHEDULE)
                        if current["enabled"] or current.get("token"):
                            configure(LIVE_SCHEDULE, {**current, "enabled": False})
                        session.pop("token")
                self.reply({"ok": True})
                return
            if self.path == "/api/schedule":
                credentials = session.get("token")
                if credentials and body.get("enabled") and not credentials.get("refresh_token"):
                    raise ValueError("Reconnect Spotify before enabling automatic updates.")
                with MUTATION:
                    schedule = configure(schedule_path(token, bool(credentials)), body, credentials)
                self.reply({"schedule": public_schedule(schedule)})
                return
            if self.path == "/api/delete":
                with MUTATION:
                    store = Store(LIVE_DATA, sync_drive=True) if session.get("token") else Store(STATE / token, seed=True)
                    spotify = Spotify(session) if session.get("token") else None
                    result = delete_playlist(store, body.get("id"), spotify)
                self.reply(result)
                return
            store, spotify = self.store(token, session)
            if self.path in {"/api/catalog/song", "/api/catalog/podcast"}:
                with MUTATION:
                    record = add_catalog(store, self.path.rsplit("/", 1)[-1], body, spotify)
                self.reply({"record": record}, 201)
            elif self.path in {"/api/generate", "/api/update"}:
                job_id = secrets.token_hex(12)
                job = {"owner": token, "status": "running", "progress": 0, "message": "Preparing the workspace"}
                JOBS[job_id] = job
                is_generate = self.path == "/api/generate"

                def report(progress, message):
                    job.update(progress=progress, message=message)

                def run():
                    try:
                        with MUTATION:
                            result = generate(store, body, report, spotify) if is_generate else update(store, report, spotify)
                        job.update(status="done", progress=100, result=result)
                    except ValueError as error:
                        job.update(status="error", message=str(error))
                    except Exception:
                        self.log_error("Playlist job could not finish")
                        job.update(status="error", message="The run could not finish. Check the saved playlist before trying again.")

                Thread(target=run, daemon=True).start()
                self.reply({"id": job_id}, 202)
            else:
                self.reply({"error": "Action not found."}, 404)
        except ValueError as error:
            self.reply({"error": str(error)}, 400)
        except (OSError, TypeError, KeyError, AttributeError):
            self.reply({"error": "The request or local catalog data could not be read."}, 422)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=os.environ.get("PORT", "3000"))
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    stop = Event()
    Thread(target=run_scheduler, args=(stop,), daemon=True).start()
    if os.environ.get("GOOGLE_DRIVE_ACCESS_TOKEN") or os.environ.get("GOOGLE_DRIVE_REFRESH_TOKEN"):
        Thread(target=run_drive_sync, args=(stop,), daemon=True).start()
    print(f"Playlist Studio is listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
