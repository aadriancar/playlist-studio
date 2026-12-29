from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zoneinfo import ZoneInfo

from app.schedules import configure, load_schedule, next_run, public_schedule, run_due, write_schedule


def instant(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


class AppScheduleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "schedule.json"

    def test_saving_timezone_and_time_changes_the_next_run(self):
        now = instant(2026, 12, 27, 12)
        first = configure(self.path, {"time": "05:00", "timezone": "Pacific/Honolulu", "enabled": True}, now=now)
        second = configure(self.path, {"time": "09:30", "timezone": "America/New_York", "enabled": True}, now=now)
        self.assertEqual(first["next_run"], instant(2026, 12, 27, 15).isoformat())
        self.assertEqual(second["next_run"], instant(2026, 12, 27, 14, 30).isoformat())
        self.assertEqual(load_schedule(self.path), second)

    def test_corrupt_time_zone_does_not_start_an_update(self):
        broken = {"enabled": True, "time": "05:00", "timezone": "Not/AZone",
                  "next_run": instant(2026, 12, 27, 15).isoformat()}
        write_schedule(self.path, broken)
        with self.assertRaisesRegex(ValueError, "saved automatic update schedule is invalid"):
            run_due(self.path, lambda _: self.fail("An invalid schedule was run"),
                    now=instant(2026, 12, 27, 16))
        self.assertEqual(load_schedule(self.path), broken)

    def test_daylight_saving_gap_and_repeat(self):
        zone = ZoneInfo("America/New_York")
        self.assertEqual(next_run("02:30", zone, instant(2026, 3, 8, 5)), instant(2026, 3, 8, 7))
        self.assertEqual(next_run("01:30", zone, instant(2026, 11, 1, 4)), instant(2026, 11, 1, 5, 30))
        self.assertEqual(next_run("01:30", zone, instant(2026, 11, 1, 5, 45)), instant(2026, 11, 2, 6, 30))

    def test_due_runs_once_and_redacts_credentials(self):
        values = {"time": "05:00", "timezone": "Pacific/Honolulu", "enabled": True}
        token = {"refresh_token": "test-credential"}
        configure(self.path, values, token, now=instant(2026, 12, 27, 13))
        self.assertNotIn("token", public_schedule(load_schedule(self.path)))
        calls = []

        def update(schedule):
            calls.append(schedule["token"])
            return {"message": "Updated one playlist.", "issues": []}

        self.assertFalse(run_due(self.path, update, now=instant(2026, 12, 27, 14, 59)))
        self.assertTrue(run_due(self.path, update, now=instant(2026, 12, 27, 15)))
        self.assertFalse(run_due(self.path, update, now=instant(2026, 12, 27, 15, 1)))
        self.assertEqual(calls, [token])
        self.assertEqual(load_schedule(self.path)["next_run"], instant(2026, 12, 28, 15).isoformat())
        configure(self.path, {**values, "enabled": False}, now=instant(2026, 12, 27, 16))
        self.assertNotIn("token", load_schedule(self.path))
        self.assertFalse(run_due(self.path, update, now=instant(2026, 12, 28, 15)))

    def test_restart_skips_old_run_and_invalid_input_preserves_state(self):
        values = {"time": "05:00", "timezone": "Pacific/Honolulu", "enabled": True}
        original = configure(self.path, values, now=instant(2026, 12, 27, 13))
        for invalid in ({"time": "25:00"}, {"timezone": "../etc/passwd"}):
            with self.assertRaises(ValueError):
                configure(self.path, {**values, **invalid})
        self.assertEqual(load_schedule(self.path), original)
        self.assertFalse(run_due(self.path, lambda _: self.fail("Old update was replayed"),
                                 now=instant(2026, 12, 29, 12)))
        self.assertEqual(load_schedule(self.path)["next_run"], instant(2026, 12, 29, 15).isoformat())


if __name__ == "__main__":
    unittest.main()
