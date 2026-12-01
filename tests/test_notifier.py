from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from gcal_notifier.config import AppConfig, NotificationSettings
from gcal_notifier.models import CalendarEvent, extract_meeting_url
from gcal_notifier.notifier import NotificationState, process_due_notifications


class NotifierLogicTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = TemporaryDirectory()
        self.state_path = Path(self.tmpdir.name) / "state.json"
        self.tz = timezone(timedelta(hours=-3))
        self.config = AppConfig(
            notifications=NotificationSettings(
                ui_style="hud",
                lead_minutes=[15, 5, 0],
                include_google_event_reminders=True,
                critical_at_or_below_minutes=1,
                play_sound=False,
            )
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_extract_meeting_url(self) -> None:
        url = extract_meeting_url(
            "Sala Norte",
            "Unirse en https://meet.google.com/abc-defg-hij puntual",
        )
        self.assertEqual(url, "https://meet.google.com/abc-defg-hij")

    @patch("gcal_notifier.notifier.send_event_alert", return_value=True)
    def test_fires_each_stage_without_duplicates(self, mock_alert) -> None:
        start = datetime(2026, 12, 1, 12, 0, tzinfo=self.tz)
        end = start + timedelta(minutes=30)
        event = CalendarEvent(uid="ev1", summary="Daily Standup", start=start, end=end)
        state = NotificationState(self.state_path)

        # 20 min before -> nothing yet
        self.assertEqual(
            process_due_notifications([event], self.config, state, now=start - timedelta(minutes=20)),
            0,
        )

        # 15 min before -> fires upcoming (blue)
        self.assertEqual(
            process_due_notifications([event], self.config, state, now=start - timedelta(minutes=15)),
            1,
        )
        self.assertEqual(mock_alert.call_args.kwargs["severity"], "upcoming")

        # Repeat 14 min before -> deduplicated
        self.assertEqual(
            process_due_notifications([event], self.config, state, now=start - timedelta(minutes=14)),
            0,
        )

        # 5 min before -> fires soon (amber)
        self.assertEqual(
            process_due_notifications([event], self.config, state, now=start - timedelta(minutes=5)),
            1,
        )
        self.assertEqual(mock_alert.call_args.kwargs["severity"], "soon")

        # At start -> fires critical (red)
        self.assertEqual(
            process_due_notifications([event], self.config, state, now=start),
            1,
        )
        self.assertEqual(mock_alert.call_count, 3)
        self.assertEqual(mock_alert.call_args.kwargs["severity"], "critical")

    @patch("gcal_notifier.notifier.send_event_alert", return_value=True)
    def test_wakeup_close_to_event_sends_single_alert_not_burst(self, mock_alert) -> None:
        start = datetime(2026, 12, 1, 14, 0, tzinfo=self.tz)
        end = start + timedelta(minutes=30)
        event = CalendarEvent(uid="ev2", summary="Demo Cliente", start=start, end=end)
        state = NotificationState(self.state_path)

        # Laptop wakes up 2 min before meeting (both 15m and 5m triggers passed)
        fired = process_due_notifications(
            [event], self.config, state, now=start - timedelta(minutes=2)
        )
        self.assertEqual(fired, 1)
        self.assertEqual(mock_alert.call_count, 1)

        # Still fires the 0m start alert when the meeting actually begins
        fired_start = process_due_notifications([event], self.config, state, now=start)
        self.assertEqual(fired_start, 1)
        self.assertEqual(mock_alert.call_count, 2)


if __name__ == "__main__":
    unittest.main()
