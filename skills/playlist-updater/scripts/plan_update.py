"""Plan and validate ordered Spotify playlist edits without calling Spotify."""

from itertools import groupby
import json
import re
import sys


BATCH_LIMIT = 100
ITEM_URI = re.compile(r"spotify:(track|episode):[A-Za-z0-9]{22}")


def item_type(uri):
    match = ITEM_URI.fullmatch(uri) if isinstance(uri, str) else None
    if not match:
        raise ValueError(f"Expected a Spotify track or episode URI: {uri!r}")
    return match[1]


def batches(values):
    for offset in range(0, len(values), BATCH_LIMIT):
        yield offset, values[offset:offset + BATCH_LIMIT]


def insertions(target, missing, originals_present):
    inserted = 0
    for is_missing, positions in groupby(range(len(target)), missing.__getitem__):
        if not is_missing:
            continue
        positions = list(positions)
        position = positions[0] + (inserted if originals_present else 0)
        for offset, uris in batches([target[index] for index in positions]):
            yield {"operation": "add", "position": position + offset, "uris": uris}
        inserted += len(positions)


def plan_update(current, target):
    """Build a plan that accounts for Spotify removing every copy of a URI."""
    if not isinstance(current, list) or not isinstance(target, list):
        raise ValueError("Current and target orders must be lists.")
    if len(current) != len(target):
        raise ValueError("An update must preserve the item count.")
    if any(item_type(old) != item_type(new) for old, new in zip(current, target)):
        raise ValueError("An update must preserve the item type at each position.")

    changed = [old != new for old, new in zip(current, target)]
    superseded = list(dict.fromkeys(uri for uri, changed_slot in zip(current, changed) if changed_slot))
    removes = [{"operation": "remove", "uris": uris} for _, uris in batches(superseded)]
    removal_set = set(superseded)

    if removal_set.isdisjoint(target):
        operations = [*insertions(target, changed, originals_present=True), *removes]
    else:
        missing = [uri in removal_set for uri in current]
        operations = [*removes, *insertions(target, missing, originals_present=False)]

    simulated = current
    for operation in operations:
        simulated = apply_operation(simulated, operation)
    if simulated != target:
        raise ValueError("The planned operations cannot reach the exact target order.")
    return operations


def apply_operation(current, operation):
    """Predict the Spotify readback after one operation."""
    uris = operation["uris"]
    if not 1 <= len(uris) <= BATCH_LIMIT:
        raise ValueError("Each Spotify mutation must contain 1 to 100 URIs.")
    if operation["operation"] == "remove":
        removed = set(uris)
        return [uri for uri in current if uri not in removed]
    if operation["operation"] == "add":
        position = operation["position"]
        if not 0 <= position <= len(current):
            raise ValueError("Insert position is outside the current playlist.")
        return current[:position] + uris + current[position:]
    raise ValueError("Unsupported playlist operation.")


def reconcile_order(live, before, after):
    """Classify a live readback for an operation recorded before an interruption."""
    if live == after:
        return "applied"
    if live == before:
        return "before"
    return "conflict"


def main():
    data = json.load(sys.stdin)
    if "operation" in data:
        result = apply_operation(data["current"], data["operation"])
    elif "live" in data:
        result = reconcile_order(data["live"], data["before"], data["after"])
    else:
        result = plan_update(data["current"], data["target"])
    json.dump(result, sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
