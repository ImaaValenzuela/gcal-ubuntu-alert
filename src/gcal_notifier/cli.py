from __future__ import annotations

import argparse
import logging
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from .config import ensure_default_config, load_config
from .daemon import CalendarNotifierDaemon
from .models import CalendarEvent
from .notifier import send_event_alert
from .providers import (
    AuthRequiredError,
    get_oauth_credentials,
    load_cached_events,
    sync_events,
)
from .service import (
    SERVICE_NAME,
    get_systemd_status,
    install_systemd_service,
    uninstall_systemd_service,
)


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _set_provider_in_config(config_path: Path, provider: str) -> None:
    text = config_path.read_text(encoding="utf-8")
    updated, count = re.subn(
        r'(?m)^provider\s*=\s*"[^"]*"',
        f'provider = "{provider}"',
        text,
        count=1,
    )
    if count == 0:
        updated = f'provider = "{provider}"\n' + text
    config_path.write_text(updated, encoding="utf-8")


def cmd_init(_args: argparse.Namespace) -> int:
    path = ensure_default_config()
    print(f"✅ Configuración lista en: {path}")
    return 0


def cmd_auth(args: argparse.Namespace) -> int:
    config = load_config()
    if args.credentials:
        src = Path(args.credentials).expanduser().resolve()
        if not src.exists():
            print(f"❌ No existe el archivo: {src}", file=sys.stderr)
            return 1
        config.credentials_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, config.credentials_path)
        os.chmod(config.credentials_path, 0o600)
        print(f"🔐 Credenciales copiadas en: {config.credentials_path}")

    if config.provider == "ical":
        _set_provider_in_config(config.config_path, "both" if config.ical_urls else "oauth")
        config = load_config(config.config_path)

    try:
        get_oauth_credentials(config, interactive=True)
    except AuthRequiredError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    print("✅ Cuenta de Google Calendar vinculada correctamente.")
    events = sync_events(config)
    print(f"📅 Sincronización inicial completada: {len(events)} eventos próximos detectados.")
    return 0


def cmd_set_ical(args: argparse.Namespace) -> int:
    url = args.url.strip()
    if not url.startswith("http"):
        print("❌ La URL iCal debe comenzar con https://", file=sys.stderr)
        return 1

    config = load_config()
    urls = list(dict.fromkeys([*config.ical_urls, url]))
    formatted_urls = ",\n    ".join(f'"{u}"' for u in urls)

    text = config.config_path.read_text(encoding="utf-8")
    new_provider = "both" if config.token_path.exists() else "ical"

    text, count_prov = re.subn(
        r'(?m)^provider\s*=\s*"[^"]*"',
        f'provider = "{new_provider}"',
        text,
        count=1,
    )
    if count_prov == 0:
        text = f'provider = "{new_provider}"\n' + text

    urls_block = f"urls = [\n    {formatted_urls}\n]"
    if re.search(r"(?ms)^\[ical\].*?^urls\s*=\s*\[.*?\]", text):
        text = re.sub(
            r"(?ms)(^\[ical\].*?^)urls\s*=\s*\[.*?\]",
            rf"\1{urls_block}",
            text,
            count=1,
        )
    else:
        text = text.rstrip() + f"\n\n[ical]\n{urls_block}\n"

    config.config_path.write_text(text, encoding="utf-8")
    config = load_config(config.config_path)

    print(f"✅ URL iCal guardada en {config.config_path} (provider = '{config.provider}')")
    try:
        events = sync_events(config)
        print(f"📅 Sincronización exitosa: {len(events)} eventos próximos encontrados.")
    except Exception as exc:
        print(f"⚠️ Se guardó la URL, pero falló la prueba de descarga: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_upcoming(_args: argparse.Namespace) -> int:
    config = load_config()
    try:
        events = sync_events(config)
    except Exception as exc:
        print(f"⚠️ No se pudo sincronizar en vivo ({exc}). Mostrando caché local...", file=sys.stderr)
        events, _ = load_cached_events(config.cache_path)

    now = datetime.now().astimezone()
    upcoming = [e for e in events if e.end > now]
    if not upcoming:
        print(f"📭 No hay eventos en las próximas {config.lookahead_hours} horas.")
        return 0

    print(f"📅 Eventos en las próximas {config.lookahead_hours} horas ({len(upcoming)}):")
    print("-" * 72)
    for ev in upcoming:
        when = (
            f"{ev.start.strftime('%Y-%m-%d')} (Todo el día)"
            if ev.all_day
            else f"{ev.start.strftime('%Y-%m-%d %H:%M')} - {ev.end.strftime('%H:%M')}"
        )
        extra = f" | 🎥 {ev.meeting_url}" if ev.meeting_url else ""
        print(f"• {when}  |  {ev.summary} [{ev.calendar_name}]{extra}")
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    config = load_config()
    now = datetime.now().astimezone()

    if args.demo_all:
        demos = [
            (
                CalendarEvent(
                    uid="demo-1",
                    summary="Sync de Producto & Diseño",
                    start=now + timedelta(minutes=10),
                    end=now + timedelta(minutes=40),
                    calendar_name="Trabajo",
                    location="Google Meet",
                    meeting_url="https://meet.google.com/new",
                ),
                "EN 10 MIN",
                "upcoming",
                0,
            ),
            (
                CalendarEvent(
                    uid="demo-2",
                    summary="Daily con el Equipo",
                    start=now,
                    end=now + timedelta(minutes=15),
                    calendar_name="Principal",
                    meeting_url="https://meet.google.com/new",
                ),
                "AHORA",
                "critical",
                1,
            ),
        ]
        ok = True
        for ev, badge, sev, idx in demos:
            ok = send_event_alert(
                ev,
                config,
                badge_text=badge,
                severity=sev,
                fallback_title=f"{badge}: {ev.summary}",
                stack_index=idx,
            ) and ok
    else:
        severity = args.severity
        mins = 15 if severity == "upcoming" else (5 if severity == "soon" else 0)
        badge = (
            "EN 15 MIN"
            if severity == "upcoming"
            else ("EN 5 MIN" if severity == "soon" else "¡EMPIEZA AHORA!")
        )
        demo_ev = CalendarEvent(
            uid="demo-single",
            summary="Sprint Planning & Demo Semanal",
            start=now + timedelta(minutes=mins),
            end=now + timedelta(minutes=mins + 30),
            calendar_name="Calendario Principal",
            location="Sala Virtual • Google Meet",
            meeting_url="https://meet.google.com/new",
            html_link="https://calendar.google.com",
        )
        ok = send_event_alert(
            demo_ev,
            config,
            badge_text=badge,
            severity=severity,
            fallback_title=f"{badge}: {demo_ev.summary}",
        )

    if ok:
        print("✅ Alerta HUD mostrada en Ubuntu correctamente.")
        return 0
    print("❌ Falló el envío de la alerta.", file=sys.stderr)
    return 1


def cmd_run(args: argparse.Namespace) -> int:
    _setup_logging(verbose=args.verbose)
    daemon = CalendarNotifierDaemon()
    daemon.run_forever()
    return 0


def cmd_install_service(_args: argparse.Namespace) -> int:
    ensure_default_config()
    unit_path = install_systemd_service()
    print(f"✅ Servicio systemd instalado y activo: {unit_path}")
    print(f"🔄 Se iniciará automáticamente cada vez que prendas tu Ubuntu.")
    print(f"📜 Ver logs en vivo: journalctl --user -u {SERVICE_NAME} -f")
    return 0


def cmd_uninstall_service(_args: argparse.Namespace) -> int:
    uninstall_systemd_service()
    print("🗑️ Servicio systemd detenido y desinstalado.")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    config = load_config()
    cached, synced_at = load_cached_events(config.cache_path)
    active, systemd_out = get_systemd_status()

    print("=== Estado de Google Calendar Ubuntu Notifier ===")
    print(f"Archivo config     : {config.config_path}")
    print(f"Proveedor activo   : {config.provider}")
    print(f"Alertas por evento : {config.notifications.lead_minutes} min antes")
    print(f"Token OAuth        : {'✅ Presente' if config.token_path.exists() else '⚪ No configurado'}")
    print(f"URLs iCal          : {len(config.ical_urls)} configurada(s)")
    print(
        f"Caché local        : {len(cached)} evento(s) "
        f"(última sync: {synced_at.strftime('%Y-%m-%d %H:%M:%S') if synced_at else 'nunca'})"
    )
    print(f"Servicio systemd   : {'🟢 ACTIVO' if active else '🔴 INACTIVO'}")
    if systemd_out:
        print("\n--- systemctl --user status ---")
        print(systemd_out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gcal-notify",
        description="Vincula Google Calendar con notificaciones nativas de Ubuntu siempre activas.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Genera el archivo config.toml por defecto")
    p_init.set_defaults(func=cmd_init)

    p_auth = sub.add_parser(
        "auth",
        help="Vincula tu cuenta de Google Calendar mediante OAuth 2.0 en el navegador",
    )
    p_auth.add_argument(
        "--credentials",
        help="Ruta al archivo credentials.json descargado de Google Cloud Console",
    )
    p_auth.set_defaults(func=cmd_auth)

    p_ical = sub.add_parser(
        "set-ical",
        help="Vincula un calendario usando la dirección secreta iCal (.ics) de Google Calendar",
    )
    p_ical.add_argument("url", help="URL secreta en formato iCal (.ics)")
    p_ical.set_defaults(func=cmd_set_ical)

    p_up = sub.add_parser("upcoming", help="Lista los próximos eventos sincronizados")
    p_up.set_defaults(func=cmd_upcoming)

    p_test = sub.add_parser("test", help="Dispara una alerta HUD de prueba en Ubuntu")
    p_test.add_argument(
        "--severity",
        choices=["upcoming", "soon", "critical"],
        default="soon",
        help="Variante de color a previsualizar (upcoming=azul, soon=ámbar, critical=rojo fijo)",
    )
    p_test.add_argument(
        "--demo-all",
        action="store_true",
        help="Muestra las 3 variantes visuales apiladas al mismo tiempo",
    )
    p_test.set_defaults(func=cmd_test)

    p_run = sub.add_parser("run", help="Ejecuta el demonio de monitoreo en primer plano")
    p_run.add_argument("-v", "--verbose", action="store_true", help="Logs detallados")
    p_run.set_defaults(func=cmd_run)

    p_inst = sub.add_parser(
        "install-service",
        help="Instala y activa el servicio automático en segundo plano (systemd --user)",
    )
    p_inst.set_defaults(func=cmd_install_service)

    p_uninst = sub.add_parser(
        "uninstall-service",
        help="Detiene y elimina el servicio automático de systemd",
    )
    p_uninst.set_defaults(func=cmd_uninstall_service)

    p_status = sub.add_parser("status", help="Muestra el estado general y del servicio")
    p_status.set_defaults(func=cmd_status)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
