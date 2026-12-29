# Playlist Studio

Create Spotify playlists from songs or a mix of songs and podcast episodes. Choose a repeating pattern, such as one episode followed by three songs, or set each slot yourself. When you refresh a playlist, Studio uses the source choices saved for each slot.

## Choose how to use it

| Option | What you need | Where changes go |
| --- | --- | --- |
| [Codex](#use-codex) | Spotify and Google Drive connectors | Spotify, local memory and private Drive files |
| [Python server](#run-the-python-server) | Python 3.10 or newer | Local demo storage by default. Live mode requires Spotify and Drive credentials. |
| [GitHub Pages](#try-the-browser-demo) | A web browser | Fictional playlists in that browser's storage |

## Use Codex

Open this repository as a Codex project and connect Spotify and Google Drive. The [project instructions](AGENTS.md) direct Codex to the playlist and catalog workflows.

Ask Codex to “Make a playlist.” The [playlist generator](skills/playlist-generator/SKILL.md) asks for the length, layout and sources, then shows the proposed order for approval. You can go back and change the draft before creating it.

The [song scanner](skills/song-scanner/SKILL.md) can find tracks from specific playlists, genres or artists, or look for songs similar to a seed track or artist. It checks saved matches first. When you supply seed songs, they go in the order you entered them. The [podcast scanner](skills/podcast-scanner/SKILL.md) selects the latest eligible episodes from the shows you choose, using listening status when available.

After creation, Codex checks the Spotify order and records the playlist ID, slots and sources in `data/playlist_memory.json`. An interrupted creation remains marked in progress until its state can be verified.

### Refresh or delete a playlist

Ask “Refresh my playlist” to run the [playlist updater](skills/playlist-updater/SKILL.md). It compares the Spotify order with the saved order and skips playlists that have changed outside Studio. It also skips pending deletions.

Ask “Delete my playlist” to run the [playlist deleter](skills/playlist-deleter/SKILL.md). If several playlists match, select the one to remove. The workflow checks ownership, records the pending deletion, removes the playlist from the connected Spotify library and deletes its memory record. Other followers may still have access to the Spotify playlist.

If deletion is interrupted, check the pending record and Spotify's current state before retrying. Resolve any Drive sync error before treating the deletion as complete.

### Schedule a Codex refresh

Connect Spotify and Google Drive to the Codex task, then choose a frequency and timezone. The [calendar file](config/updater.schedule.ics) shows an example daily schedule. Set the actual schedule in Codex.

Scheduled runs use the saved sources without asking for new choices. They leave unresolved slots unchanged and report any issues. The task runs the [preflight check](preflight/check_updater.py) before editing Spotify.

> I highly recommend using GPT-6 Luna for everyday playlist workflows. Start with Medium reasoning effor, and if a task repeatedly fails, try a higher reasoning setting.

## Run the Python server

From the project folder on macOS or Linux, run

```sh
python3 -B -m app.server --port 3000
```

Open [Playlist Studio locally](http://127.0.0.1:3000/). The server uses Python's standard library. Press Ctrl+C in the terminal to stop it.

The app starts in demo mode until you connect Spotify. Demo state is stored under `.app-state/` for the browser session and may be seeded from local memory files. Keep that directory private.

### Connect Spotify and Drive

Create or select an app in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard). Spotify's [app setup guide](https://developer.spotify.com/personal/documentation/web-api/concepts/apps) describes account and access requirements.

1. Register `http://127.0.0.1:3000/auth/callback` as a redirect URI in the Spotify app settings.
2. In the terminal that will run the server, set `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` to the app's credentials. Set `SPOTIFY_REDIRECT_URI` to the registered address.
3. Restore `playlist_memory.json`, `song_memory.json`, `podcast_memory.json` and the private `drive.json` manifest in `data/` or the directory specified by `PLAYLIST_STUDIO_DATA`.
4. Set `GOOGLE_DRIVE_REFRESH_TOKEN`, `GOOGLE_DRIVE_CLIENT_ID` and `GOOGLE_DRIVE_CLIENT_SECRET` for ongoing Drive access. For a short session, use `GOOGLE_DRIVE_ACCESS_TOKEN` instead. The credentials need access to the existing private files and their folder.
5. Start the server from that terminal. In the app, select **Connect Spotify** and sign in.

Keep credentials in the server environment. The server reads environment variables and does not load a `.env` file automatically.

### Create and manage playlists in the app

Choose **Generate a Playlist** and enter the item count. For a mix, select a repeating layout or choose the slots individually. A draft can contain up to 100 items.

Use **Browse song catalog** or **Browse podcast catalog** to search saved entries and add Spotify links. The catalogs hold up to 500 tracks and 50 shows, respectively.

Open **View existing playlists** to inspect a saved order. **Update Playlists** refreshes eligible playlists using their original sources. To remove a Studio playlist, open **Delete Playlists**, select it and confirm. If deletion is pending, **Resume** checks the saved state before retrying.

### Schedule server refreshes

Open **Update Playlists**, enable **Automatic updates** and choose a time and timezone. The server must be running when the job is due. Its state directory holds the schedule and Spotify refresh credentials, so restrict access to it. Use one scheduler per playlist.

### Host the server

For access from another device, deploy behind HTTPS with persistent, restricted storage. Set `PLAYLIST_STUDIO_DATA` and `PLAYLIST_STUDIO_STATE` to writable directories on the persistent volume. They default to `data/` and `.app-state/` in the project folder.

For a host that supplies its own `PORT`, the server can listen on all interfaces

```sh
python3 -B -m app.server --host 0.0.0.0
```

Restrict access to the host. The live catalog and server schedule are shared. Register the host's HTTPS address followed by `/auth/callback` as the Spotify redirect URI.

## Sync private memory

The memory files hold playlist records, song metadata and the podcast watchlist. `data/drive.json` maps each file to its existing Drive ID and last verified checksum. Git ignores these files.

Follow the [Drive sync instructions](skills/drive-memory.md) before reading or writing memory. After each write, including a pending update or deletion, upload the changed file and verify the readback. The live server checks that the files belong to the same private, owned Drive folder and stops on conflicting changes or an unconfirmed sync.

To compare local files with their recorded checksums, run

```sh
python3 -B preflight/check_updater.py --drive-status
```

This check does not contact Drive. Codex uses the Drive connector to sync changes. Standalone scripts write locally and rely on the calling workflow to upload and verify the result.

Keep one writer per memory file. If both local and Drive copies changed, preserve both and reconcile them before retrying.

## Try the browser demo

The GitHub Pages build uses a fictional catalog. It can generate, refresh and delete demo playlists in the current browser. The demo has no live Spotify connection or scheduled jobs.

On an iPhone, use Safari's **Add to Home Screen** to open the demo from your home screen.

### Preview or publish the Pages build

Run the tests and preview the static build locally

```sh
python3 -B -m unittest discover -s tests
python3 -B -m app.build_pages
python3 -m http.server 8000 --directory dist/pages
```

Open the [Pages preview](http://127.0.0.1:8000/). The build copies public assets and the fictional catalog into `dist/pages/`.

To publish, push the source to `main` and set **Settings → Pages → Build and deployment → Source** to **GitHub Actions**. Check **Actions → Deploy Playlist Studio demo** for the deployment result. You can also run that workflow manually. The site URL appears under **Settings → Pages**.

## Project files

| Path | Contents |
| --- | --- |
| `app/` | Python server, browser interface and static build |
| `AGENTS.md` and `skills/` | Codex workflows for generation, refresh, deletion and catalog scans |
| `preflight/` and `config/` | Memory checks and the example refresh schedule |
| `tests/` | Workflow, deletion, Drive sync, scheduler and build tests |
