# Sync private memory with Google Drive

This applies to every memory write, including playlist creation, refresh recovery records, catalog additions, scanner merges and podcast snapshots. The calling workflow must complete the Drive upload and byte verification before continuing or reporting success. A script exiting successfully only confirms the local write. If sync fails, keep the local file and report the outstanding sync. Do not acknowledge it as verified.

Use the Google Drive connector for the three JSON files in the private memory folder. The local `data/drive.json` maps each name to a Drive file ID and the SHA-256 digest of the last verified copy. Keep this file private. For an unconfigured checkout, ask for the private folder before enabling sync.

## Before reading memory

1. Check the folder and file IDs, names, ownership and sharing with Drive metadata. Stop if a file is missing, shared or ambiguous. Fetch the raw JSON using the authenticated file reference from the connector. Use the materialized path or stream the authenticated download to a private temporary file. Keep signed URLs out of logs and reports.
2. Validate all three files together with `python3 -B preflight/check_updater.py --data-dir <staging-directory>`. On a fresh hosted run, install the validated files in `data/` and initialize the local manifest with the verified IDs and digests.
3. Locally, compare the downloaded digests with the baseline and local digests from `python3 -B preflight/check_updater.py --drive-status`. If only Drive changed, replace the local file atomically. If only local changed, upload it as below. If the two copies differ and both changed, preserve both and stop for reconciliation. If they match, record that version with `--acknowledge <filename>`.

Check all three files before each generation, scan or refresh. For a new hosted workspace, download the current Drive bytes and initialize the manifest before any writes. Compare Drive metadata and a fresh download again immediately before an upload, since another run may have changed the file.

## After each write

1. Check the changed file against its baseline and a fresh download. If the remote version differs from both the baseline and the new local bytes, stop and preserve the local file. Use a single writer per playlist and avoid concurrent runs.
2. Update the existing Drive file by ID with `update_file`, the absolute local path as `file_uri` and MIME type `application/json`. Re-fetch it and compare the bytes. Only then run `python3 -B preflight/check_updater.py --acknowledge <filename>`. For identical bytes, skip the upload and acknowledge the verified file.
3. Complete this check before proceeding to the next Spotify operation. If an upload or readback fails, retain the local file and report the affected filename. Recover a pending playlist edit by checking the live Spotify order before retrying.
