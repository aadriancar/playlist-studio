---
name: playlist-generator
description: Build a Spotify playlist with songs only or an ordered mix of songs and podcast episodes. Use saved scanner results first, support repeating or custom layouts, and record the created playlist in playlist_memory.json.
---

# Spotify playlist generator

Follow [Drive sync](../drive-memory.md) before using saved memory and after every write, including writes made by scripts.

Use [song-scanner](../song-scanner/SKILL.md), [podcast-scanner](../podcast-scanner/SKILL.md), and the Spotify connector. Each slot holds one Spotify track or episode. Use supplied answers and ask only for missing choices. Start an interactive draft only when the user requests playlist creation.

## Keep interactive prompts open

For every draft question, including questions asked by either scanner, use the client's blocking user-input tool when available. Keep the turn pending until the user submits an answer or explicitly dismisses, cancels, or backs out of the prompt. Do not finish the turn, send a final response, or continue the draft while an answer is pending.

If the client only offers asynchronous input, use its supported waiting or continuation mechanism and keep the question pending. A tool acknowledgment is not an answer. If the client cannot keep a popup open, ask the question in chat and wait for the next user message. Never reissue a dismissed prompt automatically. Back returns to the previous draft step and preserves compatible answers.

## Start the draft

1. Ask “What should your playlist include?” with two selectable choices: **Songs only** and **Songs and podcasts**.
2. Ask how many total items to include. Accept a positive whole number.
3. Keep the draft in conversation state until the user is ready to create it. Accept **Back** or a request to revise any earlier answer throughout the draft, including during the scanners' questions and the final review. Return to the chosen step, keep compatible answers, and clear or recompute slots affected by the change. Saved Spotify metadata can be reused when rebuilding the draft.

## Fill the slots

Resolve repeated source choices as one batch. Group slots with identical sources, count the required tracks or episodes, and reuse the scanner's results for those slots. Keep the original slot order and apply exclusions across groups. Read each memory file once per run unless it changes. Skip scanner merges and Drive writes when nothing changed. The required checks around Spotify writes still apply.

Use [draft_slots.py](scripts/draft_slots.py) to compute slot types from the current draft. Send a JSON object on stdin to `python3 skills/playlist-generator/scripts/draft_slots.py` with `item_count`, `layout`, and `songs_between_podcasts` for a generic layout. For a custom layout, pass the choices so far as `choices` with values `song`, `podcast`, or an object `{"type": "fill_songs", "count": N}`. The legacy `fill_rest_with_songs` choice remains supported. After Back, rebuild from the retained choices. Before creating the playlist, verify that the filled slot types and count match this computed order.

### Songs only

Run the song scanner with the total item count as its target. After the scanner's selectable source prompt and any source details needed for matching, have it check `data/song_memory.json` before searching for more tracks. Randomly sample Specific playlists without replacement. For all sources, exhaust direct matches before filling remaining slots with similar songs from memory, then Spotify as needed. Use the same flow whenever a layout needs a batch of songs, with that batch's song count and any tracks already placed in the draft excluded.

Offer the song scanner’s **Songs by specific artists** source for an artist-only selection. Apply the scanner’s credit-matching rules. For **Songs similar to specific songs**, place the distinct seed tracks first in the order entered, then randomly select the remaining eligible tracks without repeats. In a mixed or custom layout, apply this ordering to the song slots assigned to those sources and preserve all podcast positions. Ask for a revised count or seed list if there are more seeds than matching song slots.

### Songs and podcasts

Ask “How should the songs and podcasts be arranged?” with **Generic layout** and **Custom layout** as selectable choices.

- **Generic layout.** Ask how many songs should go between episodes. Use a positive whole number. Starting with a podcast episode, repeat one podcast slot followed by that many song slots, stopping at the requested total even if the final group is partial. Ask which shows should supply the episode slots using the podcast scanner. Use the selected shows as the candidate pool for each podcast slot. Use the podcast scanner to pick the latest eligible episode each time, excluding episodes already assigned unless the user allows repeats. Run the song scanner once for the number of song slots. If there are too few distinct episodes, offer to select more shows, revise the layout, or explicitly allow repeated episodes.
- **Custom layout.** For each empty slot in order, display its position and offer **Song** or **Podcast**. After the first slot, also offer **Fill x with songs**. Ask for a positive number of next slots, up to the number remaining, or offer to fill the rest of the playlist. A **Song** choice starts the song scanner's source prompt and requests one matching track, using memory first and scanning for more if needed. A **Podcast** choice starts the podcast scanner's show prompt for that slot, checks `data/podcast_memory.json` before looking up missing shows, and selects the latest eligible episode from one or more shows the user supplies. If the newest candidate has already been watched or listened to, use the podcast scanner to alternate among the remaining shows until it finds an eligible candidate. **Fill x with songs** runs the songs-only flow for the chosen number of slots and keeps earlier choices. If slots remain, resume the custom layout choices. Continue until every slot is filled.

Retain the source choice behind each slot so the draft can be revised. Use distinct tracks and episodes by default. Validate selected URIs and check current availability where Spotify exposes it. Replace explicitly unplayable items with eligible matches from the same requested sources, or ask how to resolve the shortfall if there are none. If the available shows have no eligible episodes for a slot, let the user pick more shows or revise the layout. Duplicate episode placement can be allowed if the user requests it. An already watched or listened-to episode still does not qualify. Keep the agreed count and ordering when handling shortfalls.

## Name, describe, and create

1. Once every slot is filled, ask for the playlist name.
2. Ask how to handle the description with three selectable choices: **Write my own**, **Leave empty**, and **Generate a description**. Ask for the user's text when they choose to write it. Use an empty description when requested. If generating one, draft a short description grounded in the selected theme and content.
3. Show the name, description, item count, and planned order. Offer **Create playlist** and **Back**. Confirm that all slots have Spotify track or episode URIs before creating anything.
4. Check that the playlist memory can be read and has the expected structure, or initialize it if absent. Then call Spotify's `create_playlist` with the chosen name and description. New playlists are private. Once Spotify returns the new playlist URI, record it in `data/playlist_memory.json` with status `in_progress` before adding items.
5. Append the exact ordered URI list with `add_playlist_items` in sequential batches of at most 100. Record progress before and after each call. Before appending another batch, verify that the live URI order equals the recorded confirmed prefix. If a call is uncertain, reconcile its readback with the two expected prefixes before considering another append. Stop on failure or an unexpected order. Resume an incomplete creation from its stored URI only if Spotify's current contents match a prefix of the intended order and the user asks to continue. If creation itself is uncertain and no URI was returned, report the uncertainty. Avoid repeating a create call whose outcome is unclear.
6. After all appends succeed, read back the Spotify item order with `get_collection_items`, following pagination, and compare it to the draft. When count and order match, persist the confirmed count and set `library_saved` to false. Always call Spotify's `save_to_library` with the new playlist URI. On failure or uncertainty, keep the record in progress, save the error and report the library status. On resume, verify the order and retry the save if needed. On success set `library_saved` to true, mark the record `complete`, then tell the user the playlist was created and share the Spotify-returned link. If an append failed or the readback cannot verify the expected items, save the confirmed progress, leave the record incomplete, and report what Spotify confirmed and what remains uncertain.

## Playlist memory

Use `data/playlist_memory.json`, initially `{"playlists": []}`. Record each playlist by its Spotify playlist ID so a later run can reference or resume the same playlist. Store:

- `created_by` set to `playlist-studio`, plus `spotify_playlist_id`, `spotify_uri`, the Spotify-returned `spotify_url` when available, `name`, and `description`.
- `mode` (`songs_only` or `songs_and_podcasts`), `layout` (`songs_only`, `generic`, or `custom`), `requested_item_count`, and `songs_between_podcasts` for a generic layout.
- `items` in intended order, each with its 1-based `position`, `type` (`song` or `podcast`), `spotify_uri`, `name`, and Spotify link when available.
- For each song slot, `song_sources` with the original selected source types and detailed inputs, including any owner or artist qualifiers. Store verified names and URIs where resolved. Save any theme, mood, or selection preference the user actually supplied in `song_preferences`. Keep these choices independent of the track eventually selected for the slot.
- For each podcast slot, `podcast_shows` with every approved show name and Spotify show URI. Also store the parent show name and URI of the selected episode, its release date when available, and whether duplicate episode placement was authorized. Retain the full show list when a different show wins the slot.
- `status` (`in_progress` or `complete`), `confirmed_item_count`, and `created_at` as a UTC timestamp. Record `last_error` when an operation fails or verification is incomplete, and clear it after a successful resume.

Re-read the file before saving, merge by playlist ID, and preserve other records. If parsing or structure validation fails, preserve the file and report the issue before creating a playlist that could not be recorded. Write UTF-8 JSON to a temporary file in the same directory and replace the destination after a successful write.
