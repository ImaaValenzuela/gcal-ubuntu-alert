from __future__ import annotations

import os
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "gcal-ubuntu-notifier"


def get_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class NotificationSettings:
    ui_style: str = "hud"  # "hud" | "native"
    lead_minutes: list[int] = field(default_factory=lambda: [15, 5, 0])
    include_google_event_reminders: bool = True
    critical_at_or_below_minutes: int = 1
    auto_close_seconds: int = 22
    snooze_minutes: int = 5
    play_sound: bool = True
    notify_all_day_events: bool = True
    all_day_notification_time: str = "09:00"
    skip_declined: bool = True


@dataclass
class AppConfig:
    provider: str = "oauth"  # "oauth" | "ical" | "both"
    sync_interval_seconds: int = 180
    check_interval_seconds: int = 15
    lookahead_hours: int = 48
    notifications: NotificationSettings = field(default_factory=NotificationSettings)
    oauth_calendars: list[str] = field(default_factory=lambda: ["all"])
    ical_urls: list[str] = field(default_factory=list)
    config_path: Path = field(default_factory=lambda: get_config_dir() / "config.toml")

    @property
    def credentials_path(self) -> Path:
        return self.config_path.parent / "credentials.json"

    @property
    def token_path(self) -> Path:
        return self.config_path.parent / "token.json"

    @property
    def cache_path(self) -> Path:
        return get_data_dir() / "events_cache.json"

    @property
    def state_path(self) -> Path:
        return get_data_dir() / "notified_state.json"


def ensure_default_config(config_path: Path | None = None) -> Path:
    target = config_path or (get_config_dir() / "config.toml")
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    repo_example = Path(__file__).resolve().parents[2] / "config.example.toml"
    if repo_example.exists():
        shutil.copyfile(repo_example, target)
    else:
        target.write_text(
            'provider = "oauth"\n'
            "sync_interval_seconds = 180\n"
            "check_interval_seconds = 15\n"
            "lookahead_hours = 48\n\n"
            "[notifications]\n"
            'ui_style = "hud"\n'
            "lead_minutes = [15, 5, 0]\n"
            "include_google_event_reminders = true\n"
            "critical_at_or_below_minutes = 1\n"
            "auto_close_seconds = 22\n"
            "snooze_minutes = 5\n"
            "play_sound = true\n"
            "notify_all_day_events = true\n"
            'all_day_notification_time = "09:00"\n'
            "skip_declined = true\n\n"
            "[oauth]\n"
            'calendars = ["all"]\n\n'
            "[ical]\n"
            "urls = []\n",
            encoding="utf-8",
        )
    return target


def load_config(config_path: Path | None = None) -> AppConfig:
    path = ensure_default_config(config_path)
    raw = tomllib.loads(path.read_text(encoding="utf-8"))

    notif_raw = raw.get("notifications", {})
    lead_minutes = sorted(
        {max(0, int(m)) for m in notif_raw.get("lead_minutes", [15, 5, 0])},
        reverse=True,
    )

    notifications = NotificationSettings(
        ui_style=str(notif_raw.get("ui_style", "hud")).lower().strip(),
        lead_minutes=lead_minutes,
        include_google_event_reminders=bool(
            notif_raw.get("include_google_event_reminders", True)
        ),
        critical_at_or_below_minutes=int(
            notif_raw.get("critical_at_or_below_minutes", 1)
        ),
        auto_close_seconds=max(0, int(notif_raw.get("auto_close_seconds", 22))),
        snooze_minutes=max(0, int(notif_raw.get("snooze_minutes", 5))),
        play_sound=bool(notif_raw.get("play_sound", True)),
        notify_all_day_events=bool(notif_raw.get("notify_all_day_events", True)),
        all_day_notification_time=str(
            notif_raw.get("all_day_notification_time", "09:00")
        ),
        skip_declined=bool(notif_raw.get("skip_declined", True)),
    )

    oauth_raw = raw.get("oauth", {})
    ical_raw = raw.get("ical", {})

    return AppConfig(
        provider=str(raw.get("provider", "oauth")).lower().strip(),
        sync_interval_seconds=max(30, int(raw.get("sync_interval_seconds", 180))),
        check_interval_seconds=max(5, int(raw.get("check_interval_seconds", 15))),
        lookahead_hours=max(1, int(raw.get("lookahead_hours", 48))),
        notifications=notifications,
        oauth_calendars=[str(c) for c in oauth_raw.get("calendars", ["all"])],
        ical_urls=[str(u).strip() for u in ical_raw.get("urls", []) if str(u).strip()],
        config_path=path,
    )
