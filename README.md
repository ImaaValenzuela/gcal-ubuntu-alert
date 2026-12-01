# gcal-ubuntu-notifier

Demonio en Python para Ubuntu que lee tu Google Calendar y muestra una alerta en el escritorio por cada evento. Corre en segundo plano con `systemd --user` y vuelve a arrancar solo al iniciar sesión.

Por defecto avisa **15 minutos antes**, **5 minutos antes** y **al empezar**. Si el evento trae recordatorios propios en Google Calendar, también los respeta. La alerta visual es una tarjeta flotante (HUD); si GTK no está disponible, cae a `notify-send`.

## Qué hace

- Tarjeta HUD en blanco y negro, con botones para unirse a la reunión y posponer. Las alertas no críticas se cierran solas (el cierre se pausa si el cursor está encima).
- Cuando falta 1 minuto o menos, o el evento ya empezó, la alerta queda fija hasta que la cierres.
- Detecta enlaces de Google Meet, Zoom y Microsoft Teams en la ubicación, la descripción o los datos de conferencia de la API.
- Cachea las próximas 48 horas. Si no hay red, las alertas salen igual con la caché.
- Si la máquina vuelve de suspensión, resincroniza enseguida y no dispara una ráfaga de avisos ya vencidos.
- Recarga `config.toml` en cada ciclo de sync, sin reiniciar el servicio.
- Ignora eventos cancelados y aquellos en los que respondiste "No asistiré".
- OAuth usa el alcance de solo lectura `calendar.readonly`.

## Requisitos

- Ubuntu con sesión gráfica (X11; la tarjeta HUD fuerza `GDK_BACKEND=x11`).
- Python 3.11 o superior, con `venv`.
- Paquetes del sistema para la tarjeta y el fallback nativo:

```bash
sudo apt install -y python3-venv python3-gi gir1.2-gtk-3.0 libnotify-bin
```

El sonido usa `canberra-gtk-play` y, si no está, `paplay`. En una instalación típica de Ubuntu ya vienen. El HUD se lanza con `/usr/bin/python3` (el intérprete del sistema, que es el que tiene PyGObject), no con el del virtualenv.

## Instalación

```bash
git clone https://github.com/<tu-usuario>/gcal-ubuntu-notifier.git
cd gcal-ubuntu-notifier
chmod +x install.sh
./install.sh
```

El script crea `.venv`, instala el paquete en editable, enlaza `gcal-notify` en `~/.local/bin`, genera la config y dispara una alerta de prueba.

`~/.local/bin` tiene que estar en el `PATH`. Si el comando no aparece, abrí una terminal nueva o usá `./.venv/bin/gcal-notify`.

Instalación manual, equivalente:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/gcal-notify init
```

## Vincular Google Calendar

Elegí una de las dos vías. Se pueden combinar: el proveedor queda en `both` si las dos están configuradas.

### Opción A — URL secreta iCal

No hace falta Google Cloud. La URL privada da acceso de lectura a ese calendario: tratala como una credencial.

1. Abrí [Google Calendar](https://calendar.google.com).
2. **Configuración** → tu calendario → **Integrar el calendario**.
3. Copiá **Dirección secreta en formato iCal**.
4. Guardala:

```bash
gcal-notify set-ical "https://calendar.google.com/calendar/ical/.../basic.ics"
```

Podés repetir el comando para sumar más calendarios. Cada URL se agrega a `[ical].urls` y se prueba una descarga al momento.

### Opción B — API oficial (OAuth 2.0)

Cubre todos los calendarios seleccionados de la cuenta y lee el enlace nativo de Meet.

1. Entrá a [Google Cloud Console](https://console.cloud.google.com/).
2. Creá o elegí un proyecto y habilitá **Google Calendar API**.
3. En la pantalla de consentimiento OAuth, modo prueba, agregá tu correo como usuario de prueba.
4. **Credenciales → Crear credenciales → ID de cliente de OAuth → Aplicación de escritorio**. Descargá el JSON.
5. Autorizá:

```bash
gcal-notify auth --credentials ~/Descargas/client_secret_xxx.json
```

Se abre el navegador. El JSON de cliente y el token quedan en `~/.config/gcal-ubuntu-notifier/` con permisos `600`. El token se renueva solo.

## Dejarlo siempre activo

```bash
gcal-notify install-service
```

Eso escribe `~/.config/systemd/user/gcal-ubuntu-notifier.service`, lo habilita y lo arranca. El unit depende de la sesión gráfica y de la red, y `systemd` lo reinicia si el proceso se cae.

El servicio vive en la sesión de usuario: arranca al iniciar sesión y se detiene al cerrarla.

Para sacarlo:

```bash
gcal-notify uninstall-service
```

## Comandos

| Comando | Qué hace |
|---|---|
| `gcal-notify init` | Crea `~/.config/gcal-ubuntu-notifier/config.toml` si no existe |
| `gcal-notify set-ical <url>` | Agrega una URL iCal secreta y sincroniza |
| `gcal-notify auth --credentials <json>` | Copia el cliente OAuth y abre el login |
| `gcal-notify upcoming` | Lista los eventos de la ventana de lookahead |
| `gcal-notify test` | Muestra una alerta de prueba |
| `gcal-notify test --severity upcoming\|soon\|critical` | Previsualiza azul, ámbar o rojo fijo |
| `gcal-notify test --demo-all` | Muestra dos tarjetas apiladas |
| `gcal-notify run -v` | Corre el demonio en primer plano, con logs |
| `gcal-notify install-service` | Instala y activa el servicio de usuario |
| `gcal-notify uninstall-service` | Lo detiene y borra el unit |
| `gcal-notify status` | Proveedor, token, caché y estado de systemd |
| `journalctl --user -u gcal-ubuntu-notifier.service -f` | Logs en vivo |

## Configuración

El archivo real es `~/.config/gcal-ubuntu-notifier/config.toml`. `gcal-notify init` lo copia desde [`config.example.toml`](config.example.toml). El demonio vuelve a leerlo en cada sincronización.

```toml
provider = "oauth"                  # oauth | ical | both
sync_interval_seconds = 180         # mínimo efectivo: 30
check_interval_seconds = 15         # mínimo efectivo: 5
lookahead_hours = 48

[notifications]
ui_style = "hud"                    # hud | native
lead_minutes = [15, 5, 0]
include_google_event_reminders = true
critical_at_or_below_minutes = 1    # -1 desactiva el modo fijo
auto_close_seconds = 22
snooze_minutes = 5                  # 0 oculta el botón Posponer
play_sound = true
notify_all_day_events = true
all_day_notification_time = "09:00"
skip_declined = true

[oauth]
calendars = ["all"]                 # o ["primary", "trabajo@empresa.com"]

[ical]
urls = []
```

Los eventos de día completo se avisan una vez, a `all_day_notification_time`. Si abrís sesión más tarde ese día, el aviso sale al arrancar.

## Dónde quedan los datos

Nada de esto pertenece al repositorio. El `.gitignore` ya excluye `credentials.json`, `client_secret*.json`, `token.json` y `config.toml` por si alguna copia cae dentro del árbol.

| Ruta | Contenido |
|---|---|
| `~/.config/gcal-ubuntu-notifier/config.toml` | Config. Puede incluir URLs iCal secretas |
| `~/.config/gcal-ubuntu-notifier/credentials.json` | Cliente OAuth descargado de Google Cloud |
| `~/.config/gcal-ubuntu-notifier/token.json` | Token de usuario, renovable |
| `~/.local/share/gcal-ubuntu-notifier/events_cache.json` | Caché de eventos |
| `~/.local/share/gcal-ubuntu-notifier/notified_state.json` | Avisos ya enviados (se podan a 7 días) |
| `~/.config/systemd/user/gcal-ubuntu-notifier.service` | Unit generado por `install-service` |

## Desarrollo

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

Los tests cubren la deduplicación de avisos, el caso de volver de suspensión cerca de una reunión y la extracción de enlaces. No hablan con Google ni abren GTK.

```
src/gcal_notifier/
  cli.py          comandos de gcal-notify
  config.py       config.toml y rutas XDG
  providers.py    OAuth, iCal y caché
  daemon.py       bucle de sync y chequeo
  notifier.py     cuándo disparar y fallback notify-send
  hud_popup.py    tarjeta GTK3 (proceso aparte)
  service.py      unit de systemd --user
tests/test_notifier.py
config.example.toml
install.sh
```

## Licencia

[MIT](LICENSE).
