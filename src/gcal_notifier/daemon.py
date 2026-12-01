from __future__ import annotations

import logging
import signal
import time
from datetime import datetime

from .config import AppConfig, load_config
from .models import CalendarEvent
from .notifier import (
    NotificationState,
    process_due_notifications,
    send_ubuntu_notification,
)
from .providers import AuthRequiredError, load_cached_events, sync_events

logger = logging.getLogger(__name__)

AUTH_ALERT_COOLDOWN_SECONDS = 4 * 3600


class CalendarNotifierDaemon:
    def __init__(self, config: AppConfig | None = None) -> None:
        self.config = config or load_config()
        self.state = NotificationState(self.config.state_path)
        self._running = True
        self._last_sync_mono = 0.0
        self._last_auth_alert_mono = 0.0
        self._events: list[CalendarEvent] = []

    def stop(self, *_args) -> None:
        logger.info("Deteniendo demonio de Google Calendar Notifier...")
        self._running = False

    def run_forever(self) -> None:
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)

        cached, synced_at = load_cached_events(self.config.cache_path)
        if cached:
            self._events = cached
            logger.info(
                "Cargados %d eventos desde caché local (última sync: %s)",
                len(cached),
                synced_at.isoformat() if synced_at else "desconocida",
            )

        logger.info(
            "Iniciando monitoreo continuo (proveedor=%s, sync=%ds, check=%ds, alertas=%s min)",
            self.config.provider,
            self.config.sync_interval_seconds,
            self.config.check_interval_seconds,
            self.config.notifications.lead_minutes,
        )

        last_wall_clock = time.time()

        while self._running:
            now_mono = time.monotonic()
            now_wall = time.time()

            # Detect suspend/resume jump (> 3x check interval) to force immediate resync
            woke_from_suspend = (
                now_wall - last_wall_clock
            ) > max(60, self.config.check_interval_seconds * 3)
            last_wall_clock = now_wall

            should_sync = (
                self._last_sync_mono == 0.0
                or woke_from_suspend
                or (now_mono - self._last_sync_mono) >= self.config.sync_interval_seconds
            )

            if should_sync:
                if woke_from_suspend:
                    logger.info("Reanudación del sistema detectada; sincronizando calendario...")
                # Reload config dynamically so edits to config.toml apply without restart
                try:
                    self.config = load_config(self.config.config_path)
                except Exception as exc:
                    logger.warning("Error recargando config.toml (usando anterior): %s", exc)

                self._sync_safely(now_mono)

            try:
                process_due_notifications(
                    self._events,
                    self.config,
                    self.state,
                    now=datetime.now().astimezone(),
                )
            except Exception as exc:
                logger.exception("Error procesando notificaciones: %s", exc)

            self._sleep_interruptible(self.config.check_interval_seconds)

    def _sync_safely(self, now_mono: float) -> None:
        try:
            self._events = sync_events(self.config)
            self._last_sync_mono = now_mono
            logger.info(
                "Sincronización exitosa: %d eventos en las próximas %dh.",
                len(self._events),
                self.config.lookahead_hours,
            )
        except AuthRequiredError as exc:
            self._last_sync_mono = now_mono
            logger.error("Autenticación requerida: %s", exc)
            if (
                self._last_auth_alert_mono == 0.0
                or (now_mono - self._last_auth_alert_mono) >= AUTH_ALERT_COOLDOWN_SECONDS
            ):
                send_ubuntu_notification(
                    "⚠️ Google Calendar desconectado",
                    str(exc),
                    urgency="critical",
                    play_sound=True,
                    icon="dialog-warning",
                )
                self._last_auth_alert_mono = now_mono
        except Exception as exc:
            # Retry sooner (60s) when network is temporarily unavailable while still using cache
            retry_delay = min(60, self.config.sync_interval_seconds)
            self._last_sync_mono = now_mono - (
                self.config.sync_interval_seconds - retry_delay
            )
            logger.warning(
                "No se pudo sincronizar con Google Calendar (reintento en %ds, usando caché local): %s",
                retry_delay,
                exc,
            )

    def _sleep_interruptible(self, seconds: int) -> None:
        end = time.monotonic() + seconds
        while self._running and time.monotonic() < end:
            time.sleep(min(1.0, max(0.05, end - time.monotonic())))
