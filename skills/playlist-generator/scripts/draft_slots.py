"""Compute slot types for a playlist draft without contacting Spotify."""

import json
import sys


def positive_integer(value):
    return type(value) is int and value > 0


def draft_slots(item_count, layout, songs_between_podcasts=None, choices=()):
    if not positive_integer(item_count):
        raise ValueError("The total item count must be a positive whole number.")
    if layout == "songs_only":
        return ["song"] * item_count
    if layout == "generic":
        if not positive_integer(songs_between_podcasts):
            raise ValueError("Songs between podcasts must be a positive whole number.")
        cycle = songs_between_podcasts + 1
        return ["song" if position % cycle else "podcast" for position in range(item_count)]
    if layout != "custom":
        raise ValueError("Unknown playlist layout.")

    slots = []
    for choice in choices:
        if len(slots) == item_count:
            raise ValueError("There are no empty slots.")
        if choice in ("song", "podcast"):
            slots.append(choice)
        elif isinstance(choice, dict) and choice.get("type") == "fill_songs" and slots:
            count = choice.get("count")
            if not positive_integer(count) or count > item_count - len(slots):
                raise ValueError("Song count must fit the remaining slots.")
            slots.extend(["song"] * count)
        elif choice == "fill_rest_with_songs" and slots:
            slots.extend(["song"] * (item_count - len(slots)))
        else:
            raise ValueError("That choice is not available at this position.")
    return slots


def main():
    data = json.load(sys.stdin)
    slots = draft_slots(
        data["item_count"], data["layout"],
        data.get("songs_between_podcasts"), data.get("choices", []),
    )
    json.dump(slots, sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
