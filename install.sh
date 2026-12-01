#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$PROJECT_DIR/.venv"

echo "🚀 Instalando gcal-ubuntu-notifier en $PROJECT_DIR..."

if ! command -v notify-send >/dev/null 2>&1; then
    echo "📦 Instalando libnotify-bin para notificaciones nativas de Ubuntu..."
    sudo apt-get update && sudo apt-get install -y libnotify-bin
fi

# Seleccionar intérprete Python >= 3.11 con soporte completo de venv/ensurepip
PYTHON_BIN=""
for candidate in \
    python3 \
    "$HOME"/.pyenv/versions/3.1*/bin/python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -m ensurepip --version >/dev/null 2>&1; then
        PYTHON_BIN="$candidate"
        break
    fi
done

if [[ -z "$PYTHON_BIN" ]]; then
    echo "❌ No se encontró python3-venv activo. Ejecuta: sudo apt install -y python3-venv"
    exit 1
fi

echo "🐍 Usando Python: $($PYTHON_BIN --version) ($PYTHON_BIN)"
rm -rf "$VENV_DIR"
"$PYTHON_BIN" -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip -q
"$VENV_DIR/bin/pip" install -e "$PROJECT_DIR" -q

mkdir -p "$HOME/.local/bin"
ln -sf "$VENV_DIR/bin/gcal-notify" "$HOME/.local/bin/gcal-notify"

"$VENV_DIR/bin/gcal-notify" init
"$VENV_DIR/bin/gcal-notify" test

echo ""
echo "✅ Instalación lista. Comando disponible en: $HOME/.local/bin/gcal-notify"
echo ""
echo "👉 Elige cómo vincular tu Google Calendar:"
echo "   Opción A (Rápida en 30 seg - URL iCal secreta):"
echo "     gcal-notify set-ical \"https://calendar.google.com/calendar/ical/.../basic.ics\""
echo "     gcal-notify install-service"
echo ""
echo "   Opción B (API Oficial OAuth 2.0 - Todos tus calendarios y Meet links):"
echo "     gcal-notify auth --credentials ~/Descargas/credentials.json"
echo "     gcal-notify install-service"
