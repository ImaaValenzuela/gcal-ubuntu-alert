from __future__ import annotations

import os
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from gcal_notifier.config import AppConfig, NotificationSettings
from gcal_notifier.models import CalendarEvent, extract_meeting_url
from gcal_notifier.notifier import (
    NotificationState,
    _desktop_env,
    process_due_notifications,
    send_event_alert,
    send_hud_popup,
)
from gcal_notifier.service import render_unit_file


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

    def test_service_unit_targets_graphical_session(self) -> None:
        unit = render_unit_file()
        self.assertIn("PartOf=graphical-session.target", unit)
        self.assertIn("After=graphical-session.target", unit)
        self.assertIn("WantedBy=graphical-session.target", unit)
        self.assertNotIn("WantedBy=default.target", unit)

    def test_desktop_env_resolves_xauthority_from_systemd_and_refreshes_stale(self) -> None:
        xauth_file = Path(self.tmpdir.name) / ".mutter-Xwaylandauth.NEW123"
        xauth_file.write_text("cookie", encoding="utf-8")
        stale_xauth = str(Path(self.tmpdir.name) / ".mutter-Xwaylandauth.OLD")

        fake_systemd_out = (
            "DISPLAY=:0\n"
            "WAYLAND_DISPLAY=wayland-0\n"
            f"XAUTHORITY={xauth_file}\n"
            "XDG_SESSION_TYPE=wayland\n"
        )

        with (
            patch.dict(
                os.environ,
                {"XDG_RUNTIME_DIR": self.tmpdir.name, "XAUTHORITY": stale_xauth},
                clear=True,
            ),
            patch("gcal_notifier.notifier.shutil.which", return_value="/usr/bin/systemctl"),
            patch(
                "gcal_notifier.notifier.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=[], returncode=0, stdout=fake_systemd_out, stderr=""
                ),
            ),
        ):
            resolved = _desktop_env()

        self.assertEqual(resolved["DISPLAY"], ":0")
        self.assertEqual(resolved["WAYLAND_DISPLAY"], "wayland-0")
        self.assertEqual(resolved["XAUTHORITY"], str(xauth_file))
        self.assertEqual(resolved["XDG_SESSION_TYPE"], "wayland")

    def test_send_hud_popup_falls_back_when_child_fails_after_250ms(self) -> None:
        # Simulate slow startup failure (~0.25s, longer than legacy 0.15s sleep)
        real_popen = subprocess.Popen

        def slow_fail_popen(cmd, **kwargs):
            script = (
                "import sys, time; "
                "time.sleep(0.25); "
                "sys.stderr.write('Authorization required\\n'); "
                "sys.exit(2)"
            )
            return real_popen(
                [sys.executable, "-c", script],
                stdout=kwargs.get("stdout"),
                stderr=kwargs.get("stderr"),
                env=kwargs.get("env"),
            )

        event = CalendarEvent(
            uid="ev-fallback",
            summary="Reunión de prueba",
            start=datetime(2026, 12, 1, 12, 0, tzinfo=self.tz),
            end=datetime(2026, 12, 1, 12, 30, tzinfo=self.tz),
        )
        cfg = AppConfig(notifications=NotificationSettings(ui_style="hud", play_sound=True))

        with (
            patch("gcal_notifier.notifier._desktop_env", return_value={}),
            patch("gcal_notifier.notifier.subprocess.Popen", side_effect=slow_fail_popen),
            patch("gcal_notifier.notifier.play_alert_sound") as mock_sound,
            patch("gcal_notifier.notifier.send_ubuntu_notification", return_value=True) as mock_native,
        ):
            ok = send_event_alert(
                event,
                cfg,
                badge_text="EN 5 MIN",
                severity="soon",
                fallback_title="En 5 min: Reunión de prueba",
            )

        self.assertTrue(ok)
        mock_sound.assert_not_called()
        mock_native.assert_called_once()

    def test_send_hud_popup_succeeds_and_plays_sound_on_ready_token(self) -> None:
        real_popen = subprocess.Popen
        procs_to_clean: list[subprocess.Popen] = []

        def ready_popen(cmd, **kwargs):
            script = (
                "import sys, time; "
                "time.sleep(0.05); "
                "sys.stdout.write('HUD_READY\\n'); "
                "sys.stdout.flush(); "
                "time.sleep(1.0)"
            )
            proc = real_popen(
                [sys.executable, "-c", script],
                stdout=kwargs.get("stdout"),
                stderr=kwargs.get("stderr"),
                env=kwargs.get("env"),
            )
            procs_to_clean.append(proc)
            return proc

        try:
            with (
                patch("gcal_notifier.notifier._desktop_env", return_value={}),
                patch("gcal_notifier.notifier.subprocess.Popen", side_effect=ready_popen),
                patch("gcal_notifier.notifier.play_alert_sound") as mock_sound,
            ):
                ok = send_hud_popup({"title": "Test"}, play_sound=True)

            self.assertTrue(ok)
            mock_sound.assert_called_once()
        finally:
            for p in procs_to_clean:
                p.terminate()
                p.wait(timeout=2)

    def test_send_hud_popup_times_out_and_terminates_hung_child(self) -> None:
        real_popen = subprocess.Popen

        def hung_popen(cmd, **kwargs):
            return real_popen(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                stdout=kwargs.get("stdout"),
                stderr=kwargs.get("stderr"),
                env=kwargs.get("env"),
            )

        with (
            patch("gcal_notifier.notifier._desktop_env", return_value={}),
            patch("gcal_notifier.notifier._HUD_STARTUP_TIMEOUT_SECONDS", 0.2),
            patch("gcal_notifier.notifier.subprocess.Popen", side_effect=hung_popen),
            patch("gcal_notifier.notifier.play_alert_sound") as mock_sound,
        ):
            ok = send_hud_popup({"title": "Hung"}, play_sound=True)

        self.assertFalse(ok)
        mock_sound.assert_not_called()


if __name__ == "__main__":
    unittest.main()
