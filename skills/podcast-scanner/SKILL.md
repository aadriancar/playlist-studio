---
name: podcast-scanner
description: Set up or extend the Spotify podcast watchlist for the playlist generator. Resolve comma-separated podcast titles to Spotify shows and save their metadata in podcast_memory.json. Resolve the latest eligible episode of a selected show for the playlist generator.
---

# Spotify podcast scanner

Follow [Drive sync](../drive-memory.md) before using saved memory and after every write, including writes made by scripts.

Use `data/podcast_memory.json` as the watchlist.

For interactive runs, follow the [generator's prompt handling](../playlist-generator/SKILL.md#keep-interactive-prompts-open) for every question and disambiguation. Wait for a response or explicit dismissal before continuing. Return Back requests to the generator when it is the caller. Scheduled updater runs remain noninteractive.

1. If the user has not supplied podcast names, ask: “Which Spotify podcasts should I track? Separate the show names with commas. If a title contains a comma, put it in quotes.” Parse the response as a comma-separated list with CSV quoting, trim surrounding whitespace, and skip empty entries. If no names remain, ask for at least one.
2. Read the current watchlist. If the user only asks which shows are tracked, return the saved shows with their Spotify links. For new titles, use the Spotify connector's `query_catalog` with one `TALK` lookup per title, in batches of up to 10. Use the user's locale. If the user supplies a publisher, pass it as `creator`. For a title already in memory, reuse the saved match when the title and any supplied publisher identify one saved show and the user has not requested a fresh lookup.
3. From each lookup, keep only entities whose type is `TALK` and whose URI starts with `spotify:show:`. Use a single exact title match (ignoring case and surrounding whitespace) when it fits the supplied publisher, if any. For ambiguous or approximate matches, present the names, publishers when available, and Spotify links, then ask which show to use. If a catalog lookup returns no candidates, use Spotify search for that title. If it is still unresolved, ask for a Spotify show link or URI. For a user-supplied Spotify show URI, use `get_entity` and apply the same show checks. For a Spotify show link, use the show ID in the link to look up the show in Spotify. If Spotify returns no metadata and the user has identified the intended show, save the supplied name and canonical show link with an empty publishers array and `metadata_source` set to `user_provided_link`. Report that Spotify metadata could not be verified. Remove the marker if a later lookup verifies the show. Report lookup errors separately from empty results and save any other resolved matches.
4. On every scan, merge all resolved shows, including reused show records, into `data/podcast_memory.json` by Spotify show ID. Re-read the file just before merging so existing entries are carried forward. Preserve existing shows and only update fields backed by Spotify metadata. If the file is missing, start with `{"podcasts": []}`. If it cannot be parsed or has an unexpected structure, report the issue and preserve it. Write valid UTF-8 JSON using a temporary file in the same directory and replace the watchlist after the write succeeds. Repeated requests for the same show should leave one record. Use [merge_podcast_memory.py](scripts/merge_podcast_memory.py) for all additions and refreshes. Run `python3 skills/podcast-scanner/scripts/merge_podcast_memory.py` with a JSON object containing a `podcasts` array on stdin. It keeps at most 50 unique shows and evicts the oldest added shows when new shows exceed the cap. Updating an existing show does not reset its position.
5. Report what was saved or already tracked, linking each show to the URL returned by Spotify. Include any titles that still need the user's input.

Each object in `podcasts` has these fields:

- `spotify_show_id` — the ID after `spotify:show:` in the Spotify show URI.
- `spotify_uri` — the show URI returned by Spotify or formed from the ID in the supplied show link. Future episode scans can pass it to Spotify's `get_collection_items`.
- `name` — the show name returned by Spotify or supplied by the user.
- `spotify_url` — the show's Spotify URL from the connector or the supplied link.
- `publishers` — an array of creator names returned by Spotify, or an empty array when unavailable.

Only save records with all four required identifiers and display fields. Keep credentials, playback URLs, and user-specific library state out of this file. For a standalone setup request, finish after saving the watchlist and reporting the results.

When called by the scheduled updater, use only the saved source choices and Spotify results. Return missing or ambiguous inputs as unresolved and continue with other inputs. Do not prompt, wait for replies, or broaden saved sources.

## Pick the latest eligible episode for a playlist slot

Within one generation or refresh, resolve each show once and reuse its fetched pages across slots. Fetch further pages only when exclusions or release ordering require them. Batch changed watchlist snapshots into one write per scan phase, then sync it. Skip writing unchanged records. Recheck shows on the next run.

When called by the playlist generator, ask which shows to consider for the slot unless the user already supplied them. Accept a comma-separated list of one or more shows. When called by the updater, use the slot's saved show choices. Resolve by the watchlist first, look up and save any new shows, and write back the resolved show records on every run. Return the full set of approved shows as well as the selected episode. Honor Back during draft input and disambiguation.

1. Load Spotify collection results for each approved show using `get_collection_items` and keep playable or playability-unknown Spotify episodes belonging to that show. Use Spotify release dates and use collection order for ties or unreported dates. Page through additional results as needed to find the next eligible episodes. Exclude episode URIs the caller has already placed in other slots unless repeats were explicitly approved.
2. Check Spotify's available recent listening history and any explicit episode progress the connector returns for these candidates. Treat a positive progress value, an explicit history match, or the user's confirmation as evidence an episode was already watched or listened to. Treat missing progress and incomplete or unavailable history as unknown. In that case, allow the most recent otherwise eligible candidate and report that its listening status could not be verified. Do not treat an episode's presence in a saved playlist as listening history.
3. Pass the Spotify results to [select_episode.py](scripts/select_episode.py) on stdin with `python3 skills/podcast-scanner/scripts/select_episode.py`. The input has a `shows` array in user-selected order, each with a `spotify_uri` and its `episodes` array of Spotify entities. Include `consumed_uris` from verified listening history or the user and `excluded_uris` from slot assignments when applicable. The selector starts with the newest candidate. After a confirmed play, it prefers the newest candidate from a different show, falling back to the same show once alternatives run out. Page further while no eligible candidate is available or a previous page was exhausted and may affect which alternate show wins. Report any `release_order_uncertain` result. Keep the listening-history availability check separate so an episode with no progress data is reported honestly.
4. For each successful episode lookup with results, update that show's watchlist record with `last_episode_check_at` (UTC) and `latest_episode` (URI, name, Spotify link and release date when available). The snapshot describes the latest episode surfaced by Spotify before listening-history or playlist exclusions. Preserve the prior snapshot if the lookup fails, and never store listening history or progress in the watchlist.
5. Return the selected episode's URI, name, Spotify link and release date when available, its parent show URI and name, and any listening-status limitation. Return an unresolved slot if the candidates are exhausted or the available show data is insufficient. Recheck Spotify for each new draft or refresh so the selection can follow episode releases.
