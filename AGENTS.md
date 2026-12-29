# Spotify Playlist Studio

Use the Spotify connector for catalog metadata and playlist changes. Keep playlist, song, and podcast memory in `data/` and follow the [Drive sync instructions](skills/drive-memory.md) before reading or writing private memory.
After every memory write, including intermediate recovery records and script writes, sync the changed file to its existing Drive ID and verify the readback. Complete sync before continuing or reporting success. Surface any unsynced file if the connector fails.

- **Generate a playlist.** For an interactive draft, follow the [playlist generator skill](skills/playlist-generator/SKILL.md). It coordinates the scanners, draft review, Spotify creation, and playlist memory.
- **Delete a playlist.** Follow the [playlist deleter skill](skills/playlist-deleter/SKILL.md) to remove a user-created playlist from Spotify and synced memory.
- **Refresh a playlist.** Follow the [playlist updater skill](skills/playlist-updater/SKILL.md). A scheduled invocation is one unattended run using the saved choices.
- **Scan a catalog.** Use the [song scanner](skills/song-scanner/SKILL.md) or the [podcast scanner](skills/podcast-scanner/SKILL.md). Each skill owns its source options and matching rules.

The public GitHub Pages build uses fictional data. Keep private memory and credentials out of the repository and deployment artifact. Run `python3 -B -m unittest discover -s tests` after workflow changes.
