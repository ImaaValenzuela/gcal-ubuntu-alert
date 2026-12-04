#!/usr/bin/python3
"""
Minimalist Monochrome (Black & White) GTK3 floating HUD alert card for Ubuntu.
Pure GTK3 + CSS, zero python3-gi-cairo dependency, stark editorial B&W palette.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime

os.environ.setdefault("GDK_BACKEND", "x11")

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

MONTHS_ES = [
    "",
    "ENE",
    "FEB",
    "MAR",
    "ABR",
    "MAY",
    "JUN",
    "JUL",
    "AGO",
    "SEP",
    "OCT",
    "NOV",
    "DIC",
]


def detect_meeting_label(url: str | None) -> str:
    if not url:
        return "Unirse"
    low = url.lower()
    if "meet.google.com" in low:
        return "Unirse a Meet"
    if "zoom.us" in low:
        return "Unirse a Zoom"
    if "teams.microsoft.com" in low:
        return "Unirse a Teams"
    return "Unirse"


def open_url(url: str) -> None:
    subprocess.Popen(
        ["/usr/bin/xdg-open", url],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def spawn_snooze_process(payload: dict, snooze_minutes: int) -> None:
    snoozed = dict(payload)
    snoozed["badge_text"] = "POSPUESTO"
    snoozed["severity"] = "critical"
    snoozed["auto_close_seconds"] = 0
    raw_json = json.dumps(snoozed, ensure_ascii=False)
    delay_sec = max(5, int(snooze_minutes * 60))
    script_path = os.path.abspath(__file__)
    code = (
        f"import subprocess, time; "
        f"time.sleep({delay_sec}); "
        f"subprocess.Popen(['/usr/bin/python3', {script_path!r}, {raw_json!r}])"
    )
    subprocess.Popen(
        ["/usr/bin/python3", "-c", code],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


class FloatingCalendarHUD(Gtk.Window):
    CARD_WIDTH = 376
    OUTER_MARGIN = 14

    def __init__(self, payload: dict) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.payload = payload
        self.is_critical = payload.get("severity") == "critical"

        self.auto_close_seconds = float(payload.get("auto_close_seconds", 22))
        self.remaining_ms = self.auto_close_seconds * 1000.0
        self.hovered = False
        self._target_x = 0
        self._target_y = 46
        self._anim_step = 0

        self.set_title("Google Calendar")
        self.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.stick()
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_focus_on_map(False)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.set_visual(visual)

        self.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.connect("enter-notify-event", self._on_enter)
        self.connect("leave-notify-event", self._on_leave)
        self.connect("destroy", Gtk.main_quit)

        self._apply_css()
        self._build_ui()
        self._position_top_right()

        GLib.timeout_add(16, self._tick_entrance)
        if self.auto_close_seconds > 0:
            GLib.timeout_add(50, self._tick_countdown)

    def _apply_css(self) -> None:
        card_border = (
            "rgba(255, 255, 255, 0.38)"
            if self.is_critical
            else "rgba(255, 255, 255, 0.14)"
        )
        pill_bg = "#FFFFFF" if self.is_critical else "transparent"
        pill_fg = "#09090B" if self.is_critical else "#E4E4E7"
        pill_border = "#FFFFFF" if self.is_critical else "rgba(255, 255, 255, 0.22)"

        css = f"""
        window {{
            background-color: transparent;
        }}
        .hud-card {{
            background-image: none;
            background-color: #09090B;
            border: 1px solid {card_border};
            border-radius: 12px;
            box-shadow: 0 12px 30px rgba(0, 0, 0, 0.72);
            margin: {self.OUTER_MARGIN}px;
        }}
        .hud-body {{
            padding: 16px 18px 15px 18px;
        }}
        .badge-pill {{
            background-color: {pill_bg};
            color: {pill_fg};
            border: 1px solid {pill_border};
            border-radius: 5px;
            padding: 2px 8px;
            font-size: 10px;
            font-weight: 800;
            letter-spacing: 0.9px;
        }}
        .cal-source {{
            color: #71717A;
            font-size: 11.5px;
            font-weight: 500;
            letter-spacing: 0.2px;
        }}
        .date-tile {{
            background-color: #111113;
            border: 1px solid rgba(255, 255, 255, 0.16);
            border-radius: 8px;
            min-width: 44px;
        }}
        .date-month {{
            background-color: #FFFFFF;
            color: #09090B;
            border-top-left-radius: 7px;
            border-top-right-radius: 7px;
            padding: 2px 5px;
            font-size: 9px;
            font-weight: 800;
            letter-spacing: 0.8px;
        }}
        .date-day {{
            color: #FFFFFF;
            padding: 4px 5px 5px 5px;
            font-size: 16px;
            font-weight: 700;
        }}
        .event-title {{
            color: #FFFFFF;
            font-size: 15px;
            font-weight: 700;
            letter-spacing: -0.1px;
        }}
        .meta-time {{
            color: #D4D4D8;
            font-size: 12.5px;
            font-weight: 500;
        }}
        .meta-loc {{
            color: #71717A;
            font-size: 12px;
            font-weight: 400;
        }}
        .divider {{
            background-color: rgba(255, 255, 255, 0.08);
            min-height: 1px;
        }}
        button.close-btn {{
            background-image: none;
            background-color: transparent;
            border: none;
            border-radius: 6px;
            color: #71717A;
            padding: 1px 6px;
            min-height: 22px;
            min-width: 22px;
            font-size: 12px;
            box-shadow: none;
            text-shadow: none;
        }}
        button.close-btn:hover {{
            background-color: rgba(255, 255, 255, 0.10);
            color: #FFFFFF;
        }}
        button.btn-primary {{
            background-image: none;
            background-color: #FFFFFF;
            color: #09090B;
            border: 1px solid #FFFFFF;
            border-radius: 7px;
            padding: 6px 13px;
            font-size: 12px;
            font-weight: 700;
            box-shadow: none;
            text-shadow: none;
        }}
        button.btn-primary:hover {{
            background-color: #E4E4E7;
            border-color: #E4E4E7;
        }}
        button.btn-secondary {{
            background-image: none;
            background-color: transparent;
            color: #D4D4D8;
            border: 1px solid rgba(255, 255, 255, 0.16);
            border-radius: 7px;
            padding: 6px 11px;
            font-size: 12px;
            font-weight: 500;
            box-shadow: none;
            text-shadow: none;
        }}
        button.btn-secondary:hover {{
            background-color: rgba(255, 255, 255, 0.09);
            border-color: rgba(255, 255, 255, 0.30);
            color: #FFFFFF;
        }}
        progressbar.hud-progress trough {{
            background-color: rgba(255, 255, 255, 0.07);
            border: none;
            border-radius: 0px;
            min-height: 2px;
        }}
        progressbar.hud-progress progress {{
            background-image: none;
            background-color: #FFFFFF;
            border: none;
            border-radius: 0px;
            min-height: 2px;
        }}
        .progress-wrap {{
            padding: 0 12px 6px 12px;
        }}
        """
        provider = Gtk.CssProvider()
        provider.load_from_data(css.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _build_ui(self) -> None:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.get_style_context().add_class("hud-card")
        card.set_size_request(self.CARD_WIDTH, -1)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.get_style_context().add_class("hud-body")

        # --- Top Row: Minimal monochrome pill + calendar name + close ---
        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        raw_badge = str(self.payload.get("badge_text") or "EVENTO").replace("¡", "").replace("!", "")
        badge_lbl = Gtk.Label(label=raw_badge)
        badge_lbl.get_style_context().add_class("badge-pill")
        top_row.pack_start(badge_lbl, False, False, 0)

        cal_name = str(self.payload.get("calendar_name") or "Calendar")
        cal_lbl = Gtk.Label(label=cal_name)
        cal_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        cal_lbl.set_max_width_chars(24)
        cal_lbl.get_style_context().add_class("cal-source")
        top_row.pack_start(cal_lbl, False, False, 0)

        close_btn = Gtk.Button(label="✕")
        close_btn.get_style_context().add_class("close-btn")
        close_btn.connect("clicked", lambda *_: self.destroy())
        top_row.pack_end(close_btn, False, False, 0)

        body.pack_start(top_row, False, False, 0)

        # --- Middle Row: Minimal B&W date block + crisp typographic stack ---
        mid_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=13)

        month_str, day_str = self._extract_date_parts()
        date_tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        date_tile.set_valign(Gtk.Align.START)
        date_tile.get_style_context().add_class("date-tile")

        m_lbl = Gtk.Label(label=month_str)
        m_lbl.get_style_context().add_class("date-month")
        d_lbl = Gtk.Label(label=day_str)
        d_lbl.get_style_context().add_class("date-day")
        date_tile.pack_start(m_lbl, False, False, 0)
        date_tile.pack_start(d_lbl, False, False, 0)
        mid_row.pack_start(date_tile, False, False, 0)

        info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)

        title_lbl = Gtk.Label(label=str(self.payload.get("title") or "(Sin título)"))
        title_lbl.set_xalign(0.0)
        title_lbl.set_line_wrap(True)
        title_lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title_lbl.set_lines(2)
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        title_lbl.set_max_width_chars(32)
        title_lbl.get_style_context().add_class("event-title")
        info_col.pack_start(title_lbl, False, False, 0)

        time_str = str(self.payload.get("time_label") or "")
        if time_str:
            time_lbl = Gtk.Label(label=time_str)
            time_lbl.set_xalign(0.0)
            time_lbl.get_style_context().add_class("meta-time")
            info_col.pack_start(time_lbl, False, False, 0)

        location = self.payload.get("location")
        if location:
            loc_lbl = Gtk.Label(label=str(location))
            loc_lbl.set_xalign(0.0)
            loc_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            loc_lbl.set_max_width_chars(34)
            loc_lbl.get_style_context().add_class("meta-loc")
            info_col.pack_start(loc_lbl, False, False, 0)

        mid_row.pack_start(info_col, True, True, 0)
        body.pack_start(mid_row, False, False, 0)

        # --- Actions Row ---
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_margin_top(2)

        meeting_url = self.payload.get("meeting_url")
        html_link = self.payload.get("html_link")
        snooze_minutes = int(self.payload.get("snooze_minutes", 5))

        if meeting_url:
            join_btn = Gtk.Button(label=detect_meeting_label(meeting_url))
            join_btn.get_style_context().add_class("btn-primary")
            join_btn.connect("clicked", self._on_join_clicked, meeting_url)
            actions.pack_start(join_btn, True, True, 0)
        elif html_link:
            open_btn = Gtk.Button(label="Abrir Calendar")
            open_btn.get_style_context().add_class("btn-primary")
            open_btn.connect("clicked", self._on_join_clicked, html_link)
            actions.pack_start(open_btn, True, True, 0)

        if snooze_minutes > 0:
            snooze_btn = Gtk.Button(label=f"+{snooze_minutes} min")
            snooze_btn.get_style_context().add_class("btn-secondary")
            snooze_btn.connect("clicked", self._on_snooze_clicked, snooze_minutes)
            actions.pack_start(snooze_btn, False, False, 0)

        dismiss_btn = Gtk.Button(label="Cerrar")
        dismiss_btn.get_style_context().add_class(
            "btn-secondary" if (meeting_url or html_link) else "btn-primary"
        )
        dismiss_btn.connect("clicked", lambda *_: self.destroy())
        actions.pack_start(dismiss_btn, False, False, 0)

        body.pack_start(actions, False, False, 0)
        card.pack_start(body, False, False, 0)

        if self.auto_close_seconds > 0:
            prog_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            prog_wrap.get_style_context().add_class("progress-wrap")
            self.progress_bar = Gtk.ProgressBar()
            self.progress_bar.set_fraction(1.0)
            self.progress_bar.get_style_context().add_class("hud-progress")
            prog_wrap.pack_start(self.progress_bar, False, False, 0)
            card.pack_start(prog_wrap, False, False, 0)
        else:
            self.progress_bar = None

        self.add(card)

    def _extract_date_parts(self) -> tuple[str, str]:
        iso_start = self.payload.get("start_iso")
        if iso_start:
            try:
                dt = datetime.fromisoformat(iso_start)
                return MONTHS_ES[dt.month], f"{dt.day:02d}"
            except Exception:
                pass
        now = datetime.now()
        return MONTHS_ES[now.month], f"{now.day:02d}"

    def _position_top_right(self) -> None:
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        geom = monitor.get_workarea() if monitor else None
        total_w = self.CARD_WIDTH + (self.OUTER_MARGIN * 2)
        stack_offset = int(self.payload.get("stack_index", 0)) * 182

        if geom:
            self._target_x = geom.x + geom.width - total_w - 14
            self._target_y = geom.y + 10 + stack_offset
        else:
            screen = self.get_screen()
            self._target_x = screen.get_width() - total_w - 14
            self._target_y = 42 + stack_offset

        self.move(self._target_x + 28, self._target_y)

    def _tick_entrance(self) -> bool:
        self._anim_step += 1
        total_steps = 9
        t = min(1.0, self._anim_step / total_steps)
        eased = 1.0 - pow(1.0 - t, 3)
        cur_x = int(self._target_x + (1.0 - eased) * 28)
        self.move(cur_x, self._target_y)
        return t < 1.0

    def _tick_countdown(self) -> bool:
        if not self.hovered:
            self.remaining_ms -= 50.0
            if self.progress_bar:
                frac = max(
                    0.0,
                    min(1.0, self.remaining_ms / (self.auto_close_seconds * 1000.0)),
                )
                self.progress_bar.set_fraction(frac)
            if self.remaining_ms <= 0:
                self.destroy()
                return False
        return True

    def _on_enter(self, _widget: Gtk.Widget, _event: Gdk.EventCrossing) -> bool:
        self.hovered = True
        return False

    def _on_leave(self, _widget: Gtk.Widget, event: Gdk.EventCrossing) -> bool:
        if event.detail != Gdk.NotifyType.INFERIOR:
            self.hovered = False
        return False

    def _on_join_clicked(self, _btn: Gtk.Button, url: str) -> None:
        open_url(url)
        self.destroy()

    def _on_snooze_clicked(self, _btn: Gtk.Button, minutes: int) -> None:
        spawn_snooze_process(self.payload, minutes)
        self.destroy()


def _emit_ready() -> None:
    if os.environ.pop("GCAL_HUD_HANDSHAKE", None) != "1":
        return
    try:
        sys.stdout.write("HUD_READY\n")
        sys.stdout.flush()
    except BrokenPipeError:
        pass
    # Detach stdout so later library output never hits SIGPIPE after parent closes pipe
    try:
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, sys.stdout.fileno())
        finally:
            os.close(devnull_fd)
    except Exception:
        pass


def main() -> int:
    raw = ""
    if len(sys.argv) > 1:
        raw = sys.argv[1].strip()
    elif not sys.stdin.isatty():
        raw = sys.stdin.read().strip()

    payload = json.loads(raw) if raw else {}

    ok, _ = Gtk.init_check()
    if not ok:
        return 2

    win = FloatingCalendarHUD(payload)
    ready_emitted = False

    def notify_ready(*_args) -> bool:
        nonlocal ready_emitted
        if not ready_emitted:
            ready_emitted = True
            _emit_ready()
        return False

    win.connect("map-event", notify_ready)
    GLib.timeout_add(300, notify_ready)
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
