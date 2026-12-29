---
name: playlist-deleter
description: Remove a user-created Playlist Studio playlist from the connected Spotify library and playlist memory, then sync the change to Google Drive.
---

# Delete a Playlist Studio playlist

Follow [Drive sync](../drive-memory.md) before reading memory and after every write. Use the Spotify connector for Spotify operations. Spotify removes a playlist from the current user's library when it is deleted. Other followers can retain access.

1. Read and validate all three memory files with the Drive workflow. Run `python3 -B skills/playlist-deleter/scripts/playlist_memory.py list` in the restored workspace. Only offer Studio-created records, excluding demo and test fixtures. Ask the user to select a playlist if the request is ambiguous. Show the exact name and confirm removal before proceeding if the user has not already clearly authorized that specific deletion.
2. Resolve the saved URI with Spotify's `get_entity`. Verify the returned URI matches the saved ID and that the connected account is the owner. Use the returned library status and creator metadata. If the connector cannot establish the account identity, ask the user to confirm the connected account is the owner and provide its Spotify account ID. Stop on unresolved or ambiguous identity. Do not remove other people's playlists. Recheck ownership before any retry that would remove a saved item.
3. Before removing from Spotify, run `python3 -B skills/playlist-deleter/scripts/playlist_memory.py prepare --id ID --account-id OWNER_ID` with the verified ID and account ID. This saves `pending_deletion` and prevents scheduled refreshes. Sync and verify `playlist_memory.json` to its existing Drive ID before continuing. Stop if sync fails. An explicit deletion supersedes any pending update for this playlist.
4. Call `remove_from_library` with the exact resolved playlist URI. Require a successful `NOT_SAVED` result. If it was already `NOT_SAVED`, confirm the account identity and treat that as removed. If the response is uncertain, keep the pending record and check the current library status with `get_entity` before retrying. Never assume a timeout means success.
5. After Spotify confirms `NOT_SAVED`, run `python3 -B skills/playlist-deleter/scripts/playlist_memory.py finish --id ID --account-id OWNER_ID --confirmed-not-saved`. Sync and verify the changed file immediately. This removes only the selected playlist record. Leave song and podcast catalogs unchanged.
6. Report the removed playlist and the verified Drive sync. If removal or sync is incomplete, report the precise outstanding state. A pending deletion can be resumed with the same account after checking Spotify. If the final local removal was written but Drive verification failed, reconcile and sync the local file before reporting completion.

Stop if the saved record is ambiguous, malformed, or changes during preparation. Recheck ownership before retrying a Spotify removal. Never clear a pending deletion to force a refresh. Keep a single writer for each memory file while the workflow runs.
