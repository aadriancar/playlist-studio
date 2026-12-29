"""Persistent daily schedules for the app-hosted playlist updater."""

from datetime import datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

DEFAULT = {"enabled": False, "time": "05:00", "timezone": "Pacific/Honolulu"}
TIMEZONES = sorted(available_timezones() | {"UTC"})


def utc_now():
    return datetime.now(timezone.utc)


def load_schedule(path):
    if path.exists():
        record = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError("The updater schedule file is invalid.")
        return {**DEFAULT, **record}
    return DEFAULT.copy()


def write_schedule(path, schedule):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(schedule, file, indent=2)
            file.write("\n")
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def next_run(clock, zone, after):
    """Return the first daily occurrence after the reference instant, in UTC."""
    local_time = time.fromisoformat(clock)
    local_day = after.astimezone(zone).date()
    for offset in range(2):
        wall = datetime.combine(local_day + timedelta(days=offset), local_time)
        # A skipped wall time runs at the first valid local minute. A repeated
        # wall time uses the first occurrence even when checked during the second.
        while True:
            instant = wall.replace(tzinfo=zone, fold=0).astimezone(timezone.utc)
            if instant.astimezone(zone).replace(tzinfo=None) == wall:
                break
            wall += timedelta(minutes=1)
        if instant > after:
            return instant
    raise ValueError("Could not calculate the next scheduled update.")


def configure(path, values, token=None, *, now=None):
    if now is None:
        now = utc_now()
    clock = values.get("time", "")
    zone_name = values.get("timezone", "")
    enabled = values.get("enabled")
    if not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
        raise ValueError("Enter a valid time.")
    if not isinstance(zone_name, str) or zone_name not in TIMEZONES:
        raise ValueError("Choose a timezone from the list.")
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError as error:
        raise ValueError("That timezone is unavailable on this server.") from error
    if not isinstance(enabled, bool):
        raise ValueError("Choose whether automatic updates are enabled.")
    schedule = load_schedule(path)
    changed = any(schedule[key] != value for key, value in (
        ("enabled", enabled), ("time", clock), ("timezone", zone_name)
    ))
    schedule.update(enabled=enabled, time=clock, timezone=zone_name)
    if not enabled:
        schedule.pop("next_run", None)
        schedule.pop("token", None)
    else:
        if changed or not schedule.get("next_run"):
            schedule["next_run"] = next_run(clock, zone, now).isoformat()
        if token:
            schedule["token"] = token
    write_schedule(path, schedule)
    return schedule


def public_schedule(schedule):
    return {key: value for key, value in schedule.items() if key != "token"}


def run_due(path, perform_update, *, now=None):
    if now is None:
        now = utc_now()
    schedule = load_schedule(path)
    if schedule.get("last_status") == "running":
        schedule.update(last_status="interrupted", last_message="The app stopped during the last update.")
        write_schedule(path, schedule)
    target = schedule.get("next_run")
    if not schedule["enabled"] or not target:
        return False
    try:
        if not isinstance(target, str):
            raise ValueError("Expected an ISO date-time.")
        due = datetime.fromisoformat(target)
        if due.tzinfo is None:
            raise ValueError("The update time has no UTC offset.")
        zone = ZoneInfo(schedule["timezone"])
        clock = schedule["time"]
        if not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
            raise ValueError("Invalid saved update time.")
    except (TypeError, ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("The saved automatic update schedule is invalid.") from error
    if now < due:
        return False
    schedule["next_run"] = next_run(clock, zone, now).isoformat()
    if due.astimezone(zone).date() != now.astimezone(zone).date():
        write_schedule(path, schedule)
        return False
    schedule.update(last_run=now.isoformat(), last_status="running", last_message="Refreshing playlists…")
    write_schedule(path, schedule)
    try:
        result = perform_update(schedule)
        schedule.update(last_status="completed_with_issues" if result.get("issues") else "completed",
                        last_message=result["message"], last_issues=result.get("issues", []))
    except Exception as error:
        schedule.update(last_status="failed", last_message=str(error) if isinstance(error, ValueError)
                        else "The automatic update could not finish.", last_issues=[])
    write_schedule(path, schedule)
    return True
