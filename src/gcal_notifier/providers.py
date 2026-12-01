from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path

import icalendar
import recurring_ical_events
import requests
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from .config import AppConfig
from .models import CalendarEvent, extract_meeting_url

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]


class AuthRequiredError(RuntimeError):
    """Raised when OAuth credentials or user authorization are missing/expired."""


def get_oauth_credentials(config: AppConfig, interactive: bool = False) -> Credentials:
    creds: Credentials | None = None

    if config.token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(
                str(config.token_path), SCOPES
            )
        except Exception as exc:
            logger.warning("No se pudo leer token.json existente: %s", exc)
            creds = None

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token(config.token_path, creds)
            return creds
        except RefreshError as exc:
            if not interactive:
                raise AuthRequiredError(
                    "La sesión de Google Calendar expiró o fue revocada. "
                    "Ejecuta `gcal-notify auth` en tu terminal para reconectar."
                ) from exc
            logger.warning("Refresh token expirado; iniciando login interactivo...")

    if not interactive:
        raise AuthRequiredError(
            f"No hay sesión activa en {config.token_path}. "
            "Ejecuta `gcal-notify auth` primero para autorizar tu Google Calendar."
        )

    if not config.credentials_path.exists():
        raise AuthRequiredError(
            f"Falta el archivo OAuth `{config.credentials_path}`.\n"
            "Descárgalo desde Google Cloud Console (OAuth 2.0 Client ID -> Desktop App) "
            f"y guárdalo en `{config.credentials_path}`, o usa el modo iCal con `gcal-notify set-ical <URL>`."
        )

    flow = InstalledAppFlow.from_client_secrets_file(
        str(config.credentials_path), SCOPES
    )
    creds = flow.run_local_server(port=0, open_browser=True)
    _save_token(config.token_path, creds)
    return creds


def _save_token(token_path: Path, creds: Credentials) -> None:
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    os.chmod(token_path, 0o600)


def _local_tz():
    return datetime.now().astimezone().tzinfo


def _parse_google_dt(dt_obj: dict, local_tz) -> tuple[datetime, bool]:
    if "dateTime" in dt_obj:
        parsed = datetime.fromisoformat(dt_obj["dateTime"]).astimezone(local_tz)
        return parsed, False
    raw_date = date.fromisoformat(dt_obj["date"])
    parsed = datetime.combine(raw_date, time(0, 0), tzinfo=local_tz)
    return parsed, True


def _user_declined(item: dict) -> bool:
    for attendee in item.get("attendees", []):
        if attendee.get("self") and attendee.get("responseStatus") == "declined":
            return True
    return False


def _extract_conference_url(item: dict) -> str | None:
    if item.get("hangoutLink"):
        return str(item["hangoutLink"])
    conf = item.get("conferenceData") or {}
    for ep in conf.get("entryPoints", []):
        if ep.get("entryPointType") == "video" and ep.get("uri"):
            return str(ep["uri"])
    return extract_meeting_url(item.get("location"), item.get("description"))


def fetch_oauth_events(
    config: AppConfig, start_window: datetime, end_window: datetime
) -> list[CalendarEvent]:
    creds = get_oauth_credentials(config, interactive=False)
    service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    local_tz = _local_tz()

    calendar_targets: list[tuple[str, str, list[int]]] = []
    want_all = any(c.lower() == "all" for c in config.oauth_calendars)

    cal_list_resp = service.calendarList().list().execute()
    cal_items = cal_list_resp.get("items", [])

    if want_all:
        for cal in cal_items:
            if cal.get("selected", True) and not cal.get("deleted", False):
                default_rem = [
                    int(r["minutes"])
                    for r in cal.get("defaultReminders", [])
                    if "minutes" in r
                ]
                calendar_targets.append(
                    (
                        cal["id"],
                        cal.get("summaryOverride") or cal.get("summary") or cal["id"],
                        default_rem,
                    )
                )
    else:
        by_id = {c["id"]: c for c in cal_items}
        for target_id in config.oauth_calendars:
            meta = by_id.get(target_id, {})
            default_rem = [
                int(r["minutes"])
                for r in meta.get("defaultReminders", [])
                if "minutes" in r
            ]
            name = meta.get("summaryOverride") or meta.get("summary") or target_id
            calendar_targets.append((target_id, name, default_rem))

    events: list[CalendarEvent] = []
    time_min = start_window.astimezone().isoformat()
    time_max = end_window.astimezone().isoformat()

    for cal_id, cal_name, cal_default_reminders in calendar_targets:
        page_token = None
        while True:
            resp = (
                service.events()
                .list(
                    calendarId=cal_id,
                    timeMin=time_min,
                    timeMax=time_max,
                    singleEvents=True,
                    orderBy="startTime",
                    maxResults=250,
                    pageToken=page_token,
                )
                .execute()
            )
            for item in resp.get("items", []):
                if item.get("status") == "cancelled":
                    continue
                if config.notifications.skip_declined and _user_declined(item):
                    continue
                start_raw = item.get("start")
                end_raw = item.get("end")
                if not start_raw or not end_raw:
                    continue

                start_dt, all_day = _parse_google_dt(start_raw, local_tz)
                end_dt, _ = _parse_google_dt(end_raw, local_tz)

                reminders_info = item.get("reminders") or {}
                if reminders_info.get("useDefault", True):
                    custom_rem = list(cal_default_reminders)
                else:
                    custom_rem = [
                        int(r["minutes"])
                        for r in reminders_info.get("overrides", [])
                        if "minutes" in r
                    ]

                event_id = item.get("id") or f"{start_dt.isoformat()}-{item.get('summary')}"
                uid = f"oauth:{cal_id}:{event_id}:{start_dt.isoformat()}"

                events.append(
                    CalendarEvent(
                        uid=uid,
                        summary=str(item.get("summary") or "(Sin título)"),
                        start=start_dt,
                        end=end_dt,
                        all_day=all_day,
                        calendar_name=cal_name,
                        location=item.get("location"),
                        meeting_url=_extract_conference_url(item),
                        html_link=item.get("htmlLink"),
                        custom_reminders_minutes=custom_rem,
                    )
                )

            page_token = resp.get("nextPageToken")
            if not page_token:
                break

    return events


def _normalize_ical_dt(raw_val, local_tz) -> tuple[datetime, bool]:
    if isinstance(raw_val, datetime):
        if raw_val.tzinfo is None:
            return raw_val.replace(tzinfo=local_tz), False
        return raw_val.astimezone(local_tz), False
    if isinstance(raw_val, date):
        return datetime.combine(raw_val, time(0, 0), tzinfo=local_tz), True
    raise ValueError(f"Fecha iCal no soportada: {raw_val!r}")


def fetch_ical_events(
    config: AppConfig, start_window: datetime, end_window: datetime
) -> list[CalendarEvent]:
    local_tz = _local_tz()
    events: list[CalendarEvent] = []

    for idx, url in enumerate(config.ical_urls, start=1):
        resp = requests.get(url, timeout=20)
        resp.raise_for_status()
        cal = icalendar.Calendar.from_ical(resp.content)
        cal_name = str(cal.get("X-WR-CALNAME") or f"Calendario iCal #{idx}")

        expanded = recurring_ical_events.of(cal).between(start_window, end_window)
        for comp in expanded:
            status = str(comp.get("STATUS") or "").upper()
            if status == "CANCELLED":
                continue

            dtstart = comp.get("DTSTART")
            if not dtstart:
                continue
            start_dt, all_day = _normalize_ical_dt(dtstart.dt, local_tz)

            dtend = comp.get("DTEND")
            if dtend:
                end_dt, _ = _normalize_ical_dt(dtend.dt, local_tz)
            else:
                end_dt = start_dt + (timedelta(days=1) if all_day else timedelta(hours=1))

            summary = str(comp.get("SUMMARY") or "(Sin título)")
            location = str(comp.get("LOCATION")) if comp.get("LOCATION") else None
            description = str(comp.get("DESCRIPTION")) if comp.get("DESCRIPTION") else None
            raw_uid = str(comp.get("UID") or summary)
            meeting_url = extract_meeting_url(location, description, str(comp.get("URL") or ""))

            # Extract VALARM triggers if present
            custom_rem: list[int] = []
            for sub in comp.subcomponents:
                if sub.name == "VALARM":
                    trig = sub.get("TRIGGER")
                    if trig and isinstance(getattr(trig, "dt", None), timedelta):
                        minutes = int(-trig.dt.total_seconds() // 60)
                        if minutes >= 0:
                            custom_rem.append(minutes)

            uid = f"ical:{idx}:{raw_uid}:{start_dt.isoformat()}"
            events.append(
                CalendarEvent(
                    uid=uid,
                    summary=summary,
                    start=start_dt,
                    end=end_dt,
                    all_day=all_day,
                    calendar_name=cal_name,
                    location=location,
                    meeting_url=meeting_url,
                    html_link=None,
                    custom_reminders_minutes=custom_rem,
                )
            )

    return events


def sync_events(config: AppConfig, now: datetime | None = None) -> list[CalendarEvent]:
    current = now or datetime.now().astimezone()
    start_window = current - timedelta(hours=12)
    end_window = current + timedelta(hours=config.lookahead_hours)

    collected: list[CalendarEvent] = []
    provider = config.provider

    if provider in ("oauth", "both"):
        collected.extend(fetch_oauth_events(config, start_window, end_window))

    if provider in ("ical", "both"):
        if not config.ical_urls and provider == "ical":
            raise AuthRequiredError(
                "El modo `ical` está activo pero no hay URLs configuradas. "
                "Ejecuta `gcal-notify set-ical <TU_URL_ICAL>` o edita config.toml."
            )
        collected.extend(fetch_ical_events(config, start_window, end_window))

    if provider not in ("oauth", "ical", "both"):
        raise ValueError(f"Proveedor desconocido en config.toml: {provider!r}")

    # Deduplicate by uid & sort chronologically
    unique_by_uid = {ev.uid: ev for ev in collected}
    sorted_events = sorted(unique_by_uid.values(), key=lambda e: e.start)
    save_cached_events(config.cache_path, sorted_events, current)
    return sorted_events


def save_cached_events(
    cache_path: Path, events: list[CalendarEvent], synced_at: datetime
) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "synced_at": synced_at.isoformat(),
        "events": [e.to_dict() for e in events],
    }
    tmp = cache_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(cache_path)


def load_cached_events(cache_path: Path) -> tuple[list[CalendarEvent], datetime | None]:
    if not cache_path.exists():
        return [], None
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        synced_at = (
            datetime.fromisoformat(raw["synced_at"]) if raw.get("synced_at") else None
        )
        events = [CalendarEvent.from_dict(item) for item in raw.get("events", [])]
        return events, synced_at
    except Exception as exc:
        logger.warning("No se pudo cargar caché local de eventos: %s", exc)
        return [], None
