"""Remove Studio-created playlists from the connected library and saved memory."""

import re

ID = re.compile(r"[A-Za-z0-9]{22}")


def eligible(record, *, demo):
    """Recognize Studio records, including records created before the origin marker."""
    return (
        isinstance(record, dict)
        and not record.get("test_fixture")
        and isinstance(record.get("name"), str) and bool(record["name"].strip())
        and bool(record.get("demo")) == demo
        and record.get("status") in {"complete", "in_progress"}
        and isinstance(record.get("spotify_playlist_id"), str)
        and bool(ID.fullmatch(record["spotify_playlist_id"]))
        and record.get("spotify_uri") in (None, f"spotify:playlist:{record['spotify_playlist_id']}")
        and (record.get("created_by") == "playlist-studio"
             or ("created_by" not in record and
                 (record.get("layout") in {"songs_only", "generic", "custom"}
                  or record.get("mode") in {"songs_only", "songs_and_podcasts"})))
    )


def find_record(store, playlist_id, *, demo):
    return select_record(store.read("playlist"), playlist_id, demo=demo)


def select_record(rows, playlist_id, *, demo):
    if not isinstance(playlist_id, str) or not ID.fullmatch(playlist_id):
        raise ValueError("Choose a valid saved playlist.")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Invalid playlist memory. Repair it before deleting.")
    matches = [row for row in rows if row.get("spotify_playlist_id") == playlist_id]
    if len(matches) != 1 or not eligible(matches[0], demo=demo):
        raise ValueError("This playlist is not an eligible Playlist Studio playlist.")
    uri = matches[0].get("spotify_uri")
    if uri and uri != f"spotify:playlist:{playlist_id}":
        raise ValueError("The saved playlist URI does not match its ID.")
    return matches[0]


def pending_account(record, *, demo):
    if "pending_deletion" not in record:
        return None
    pending = record["pending_deletion"]
    if not isinstance(pending, dict) or "account_id" not in pending:
        raise ValueError("The saved deletion record is invalid. Reconcile it before continuing.")
    account = pending["account_id"]
    if (demo and account is not None) or (not demo and
                                         (not isinstance(account, str) or not account.strip())):
        raise ValueError("The saved deletion account is invalid. Reconcile it before continuing.")
    return account


def prepare(store, playlist_id, *, demo, account_id=None):
    record = find_record(store, playlist_id, demo=demo)
    if not demo and (not isinstance(account_id, str) or not account_id.strip()):
        raise ValueError("The Spotify account could not be verified.")
    if "pending_deletion" in record:
        if pending_account(record, demo=demo) != account_id:
            raise ValueError("Reconnect the Spotify account that started this deletion.")
        store.publish("playlist")
        return record
    previous = dict(record)
    record["pending_deletion"] = {"account_id": account_id}
    store.upsert_playlist(record, expected_record=previous)
    return record


def finish(store, playlist_id, *, demo, account_id=None):
    rows = store.read("playlist")
    record = select_record(rows, playlist_id, demo=demo)
    if "pending_deletion" not in record or pending_account(record, demo=demo) != account_id:
        raise ValueError("A matching pending deletion is required.")
    remaining = [row for row in rows if row.get("spotify_playlist_id") != playlist_id]
    try:
        store.write("playlist", remaining, expected_rows=rows)
    except (OSError, ValueError) as error:
        if not getattr(store, "drive", None):
            raise
        # Keep the local result. An upload may have succeeded even if readback failed.
        raise ValueError("Playlist removal could not be confirmed on Drive. Check playlist_memory.json and reconcile Drive before continuing.") from error
    return record["name"]


def delete_playlist(store, playlist_id, spotify=None):
    demo = spotify is None
    record = find_record(store, playlist_id, demo=demo)
    account_id = None
    uri = f"spotify:playlist:{playlist_id}"
    if spotify:
        account = spotify.api("me")
        account_id = account.get("id") if isinstance(account, dict) else None
        if not isinstance(account_id, str) or not account_id.strip():
            raise ValueError("The Spotify account could not be verified.")
        def verify_owner():
            details = spotify.api(f"playlists/{playlist_id}")
            owner = details.get("owner") if isinstance(details, dict) else None
            if (not isinstance(details, dict) or details.get("id") != playlist_id
                    or not isinstance(owner, dict) or owner.get("id") != account_id):
                raise ValueError("Only playlists owned by the connected Spotify account can be removed.")

        if "pending_deletion" not in record:
            verify_owner()
        elif pending_account(record, demo=False) != account_id:
            raise ValueError("Reconnect the Spotify account that started this deletion.")
    record = prepare(store, playlist_id, demo=demo, account_id=account_id)
    if spotify:
        def saved():
            result = spotify.api("me/library/contains", uris=uri)
            if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], bool):
                raise ValueError("Spotify could not confirm library status. Deletion remains pending.")
            return result[0]

        if saved():
            # A resumed operation must recheck ownership before making a new mutation.
            verify_owner()
            spotify.api("me/library", method="DELETE", uris=uri)
            if saved():
                raise ValueError("Spotify still lists the playlist. Deletion remains pending.")
    name = finish(store, playlist_id, demo=demo, account_id=account_id)
    return {"message": f"Removed {name} from Playlist Studio" +
            ("." if demo else " and the connected Spotify library."), "name": name}
