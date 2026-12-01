from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time as time_mod
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from .config import AppConfig
from .models import CalendarEvent

logger = logging.getLogger(__name__)

SOUND_FILES = [
    "/usr/share/sounds/freedesktop/stereo/message-new-instant.oga",
    "/usr/share/sounds/freedesktop/stereo/complete.oga",
    "/usr/share/sounds/freedesktop/stereo/bell.oga",
    "/usr/share/sounds/ubuntu/stereo/message-new-instant.ogg",
]

_ACTIVE_HUD_PROCS: list[subprocess.Popen] = []


def _desktop_env() -> dict[str, str]:
    env = os.environ.copy()
    uid = os.getuid()
    runtime_dir = Path(f"/run/user/{uid}")
    if "XDG_RUNTIME_DIR" not in env and runtime_dir.exists():
        env["XDG_RUNTIME_DIR"] = str(runtime_dir)
    if "DBUS_SESSION_BUS_ADDRESS" not in env and (runtime_dir / "bus").exists():
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime_dir / 'bus'}"
    if "DISPLAY" not in env:
        for disp_num in (0, 1):
            if Path(f"/tmp/.X11-unix/X{disp_num}").exists():
                env["DISPLAY"] = f":{disp_num}"
                break
    return env


def play_alert_sound() -> None:
    env = _desktop_env()
    canberra = shutil.which("canberra-gtk-play")
    if canberra:
        subprocess.Popen(
            [canberra, "-i", "message-new-instant", "-d", "Google Calendar"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        return

    paplay = shutil.which("paplay")
    if paplay:
        for snd in SOUND_FILES:
            if Path(snd).exists():
                subprocess.Popen(
                    [paplay, snd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                )
                return


def _next_stack_slot() -> int:
    global _ACTIVE_HUD_PROCS
    _ACTIVE_HUD_PROCS = [p for p in _ACTIVE_HUD_PROCS if p.poll() is None]
    return min(len(_ACTIVE_HUD_PROCS), 3)


def send_hud_popup(payload: dict[str, Any], *, play_sound: bool = True) -> bool:
    system_python = Path("/usr/bin/python3")
    hud_script = Path(__file__).with_name("hud_popup.py")
    if not system_python.exists() or not hud_script.exists():
        return False

    slot = payload.get("stack_index")
    if slot is None:
        payload = {**payload, "stack_index": _next_stack_slot()}

    env = _desktop_env()
    env["GDK_BACKEND"] = "x11"

    try:
        raw_payload = json.dumps(payload, ensure_ascii=False)
        proc = subprocess.Popen(
            [str(system_python), str(hud_script), raw_payload],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=env,
        )

        # Verify startup did not fail immediately
        time_mod.sleep(0.15)
        if proc.poll() not in (None, 0):
            err_msg = (
                proc.stderr.read().decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            logger.warning("HUD popup falló (code=%s): %s", proc.returncode, err_msg)
            return False

        _ACTIVE_HUD_PROCS.append(proc)
        if play_sound:
            play_alert_sound()
        return True
    except Exception as exc:
        logger.warning("No se pudo abrir la tarjeta HUD (usando fallback nativo): %s", exc)
        return False


def send_ubuntu_notification(
    title: str,
    body: str,
    *,
    urgency: str = "normal",
    play_sound: bool = True,
    icon: str = "x-office-calendar",
) -> bool:
    """Plain-text native notify-send fallback (free of raw HTML tags)."""
    notify_bin = shutil.which("notify-send")
    if not notify_bin:
        logger.error("No se encontró `notify-send` en el sistema.")
        return False

    cmd = [
        notify_bin,
        "--app-name=Google Calendar",
        f"--urgency={urgency}",
        f"--icon={icon}",
        title,
        body,
    ]
    try:
        subprocess.run(cmd, check=True, timeout=10, env=_desktop_env())
        if play_sound:
            play_alert_sound()
        return True
    except Exception as exc:
        logger.error("Error ejecutando notify-send: %s", exc)
        return False


def send_event_alert(
    event: CalendarEvent,
    config: AppConfig,
    *,
    badge_text: str,
    severity: str,
    fallback_title: str,
    stack_index: int | None = None,
) -> bool:
    notif_cfg = config.notifications
    time_label = (
        "Todo el día"
        if event.all_day
        else f"{event.start.strftime('%H:%M')} – {event.end.strftime('%H:%M')}"
    )

    is_critical = severity == "critical"
    auto_close = 0 if is_critical else notif_cfg.auto_close_seconds

    if notif_cfg.ui_style == "hud":
        payload: dict[str, Any] = {
            "title": event.summary,
            "badge_text": badge_text,
            "severity": severity,
            "calendar_name": event.calendar_name,
            "time_label": time_label,
            "location": event.location,
            "meeting_url": event.meeting_url,
            "html_link": event.html_link,
            "start_iso": event.start.isoformat(),
            "auto_close_seconds": auto_close,
            "snooze_minutes": notif_cfg.snooze_minutes,
        }
        if stack_index is not None:
            payload["stack_index"] = stack_index
        if send_hud_popup(payload, play_sound=notif_cfg.play_sound):
            return True

    # Clean plain-text fallback without raw HTML tags
    lines = [f"{time_label}  •  {event.calendar_name}"]
    if event.location:
        lines.append(f"Lugar: {event.location}")
    if event.meeting_url:
        lines.append(f"Reunión: {event.meeting_url}")
    return send_ubuntu_notification(
        fallback_title,
        "\n".join(lines),
        urgency="critical" if is_critical else "normal",
        play_sound=notif_cfg.play_sound,
    )


class NotificationState:
    """Persists sent notification keys so restarts never duplicate alerts."""

    RETENTION_SECONDS = 7 * 24 * 3600

    def __init__(self, state_path: Path) -> None:
        self.state_path = state_path
        self._sent: dict[str, float] = {}
        self._load()

    def _load(self) -> None:
        if not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._sent = {str(k): float(v) for k, v in raw.items()}
        except Exception as exc:
            logger.warning("No se pudo leer estado de notificaciones: %s", exc)

    def save(self) -> None:
        cutoff = time_mod.time() - self.RETENTION_SECONDS
        self._sent = {k: ts for k, ts in self._sent.items() if ts >= cutoff}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._sent, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def has_sent(self, key: str) -> bool:
        return key in self._sent

    def mark_sent(self, *keys: str) -> None:
        now_ts = time_mod.time()
        for key in keys:
            self._sent[key] = now_ts


def _parse_hhmm(value: str) -> time:
    try:
        parts = value.strip().split(":")
        return time(int(parts[0]), int(parts[1]))
    except Exception:
        return time(9, 0)


def process_due_notifications(
    events: list[CalendarEvent],
    config: AppConfig,
    state: NotificationState,
    now: datetime | None = None,
) -> int:
    current = now or datetime.now().astimezone()
    notif_cfg = config.notifications
    fired_count = 0
    dirty = False

    for event in events:
        if event.all_day:
            if not notif_cfg.notify_all_day_events:
                continue
            today = current.date()
            if not (event.start.date() <= today < event.end.date()):
                continue
            target_clock = _parse_hhmm(notif_cfg.all_day_notification_time)
            trigger_dt = datetime.combine(today, target_clock, tzinfo=current.tzinfo)
            key = f"{event.uid}:allday:{today.isoformat()}"
            if current >= trigger_dt and not state.has_sent(key):
                if send_event_alert(
                    event,
                    config,
                    badge_text="TODO EL DÍA • HOY",
                    severity="upcoming",
                    fallback_title=f"Hoy: {event.summary}",
                ):
                    state.mark_sent(key)
                    dirty = True
                    fired_count += 1
            continue

        if current >= event.end:
            continue

        triggers_set = set(notif_cfg.lead_minutes)
        if notif_cfg.include_google_event_reminders:
            triggers_set.update(m for m in event.custom_reminders_minutes if m >= 0)
        if not triggers_set:
            triggers_set.add(0)

        sorted_leads = sorted(triggers_set, reverse=True)
        due_leads = [
            lead
            for lead in sorted_leads
            if current >= (event.start - timedelta(minutes=lead))
        ]
        if not due_leads:
            continue

        active_lead = due_leads[-1]
        active_key = f"{event.uid}:lead:{active_lead}"
        superseded_keys = [f"{event.uid}:lead:{lead}" for lead in due_leads]

        if state.has_sent(active_key):
            continue

        delta_seconds = (event.start - current).total_seconds()
        minutes_left = round(delta_seconds / 60)

        is_critical = (
            notif_cfg.critical_at_or_below_minutes >= 0
            and max(0, minutes_left) <= notif_cfg.critical_at_or_below_minutes
        )

        if minutes_left > 5:
            badge_text = f"EN {minutes_left} MIN"
            severity = "critical" if is_critical else "upcoming"
            fallback_title = f"En {minutes_left} min: {event.summary}"
        elif minutes_left > 1:
            badge_text = f"EN {minutes_left} MIN"
            severity = "critical" if is_critical else "soon"
            fallback_title = f"En {minutes_left} min: {event.summary}"
        elif minutes_left == 1:
            badge_text = "EN 1 MINUTO"
            severity = "critical" if is_critical else "soon"
            fallback_title = f"En 1 min: {event.summary}"
        elif minutes_left >= -1:
            badge_text = "¡EMPIEZA AHORA!"
            severity = "critical"
            fallback_title = f"¡Empieza ahora!: {event.summary}"
        else:
            elapsed = abs(minutes_left)
            badge_text = f"EN CURSO • HACE {elapsed}M"
            severity = "critical"
            fallback_title = f"En curso (hace {elapsed} min): {event.summary}"

        if send_event_alert(
            event,
            config,
            badge_text=badge_text,
            severity=severity,
            fallback_title=fallback_title,
        ):
            state.mark_sent(*superseded_keys)
            dirty = True
            fired_count += 1
            logger.info("Alerta mostrada [%s]: %s", badge_text, event.summary)

    if dirty:
        state.save()

    return fired_count
