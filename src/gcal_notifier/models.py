from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

MEETING_URL_REGEX = re.compile(
    r"https?://(?:meet\.google\.com/[a-z0-9-]+|"
    r"[a-z0-9.-]*zoom\.us/[jw]/[^\s<>\"']+|"
    r"teams\.microsoft\.com/l/meetup-join/[^\s<>\"']+)",
    re.IGNORECASE,
)


def extract_meeting_url(*texts: str | None) -> str | None:
    for text in texts:
        if not text:
            continue
        match = MEETING_URL_REGEX.search(text)
        if match:
            return match.group(0)
    return None


@dataclass
class CalendarEvent:
    uid: str
    summary: str
    start: datetime
    end: datetime
    all_day: bool = False
    calendar_name: str = "Google Calendar"
    location: str | None = None
    meeting_url: str | None = None
    html_link: str | None = None
    custom_reminders_minutes: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "summary": self.summary,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "all_day": self.all_day,
            "calendar_name": self.calendar_name,
            "location": self.location,
            "meeting_url": self.meeting_url,
            "html_link": self.html_link,
            "custom_reminders_minutes": self.custom_reminders_minutes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CalendarEvent:
        return cls(
            uid=str(data["uid"]),
            summary=str(data.get("summary") or "(Sin título)"),
            start=datetime.fromisoformat(data["start"]),
            end=datetime.fromisoformat(data["end"]),
            all_day=bool(data.get("all_day", False)),
            calendar_name=str(data.get("calendar_name") or "Google Calendar"),
            location=data.get("location"),
            meeting_url=data.get("meeting_url"),
            html_link=data.get("html_link"),
            custom_reminders_minutes=[
                int(m) for m in data.get("custom_reminders_minutes", [])
            ],
        )
