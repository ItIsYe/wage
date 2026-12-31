#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip sqlite3 i2c-tools jq curl
if ! command -v chromium-browser >/dev/null 2>&1 && ! command -v chromium >/dev/null 2>&1; then
  sudo apt-get install -y chromium-browser || sudo apt-get install -y chromium || true
fi
# HDMI-Bildschirm unter Wayland abschalten bzw. per DDC/CI dimmen (screen_save.py); einzeln, damit ein fehlendes
# Paket nichts blockiert
for pkg in wlopm wlr-randr ddcutil; do
  sudo apt-get install -y "$pkg" || echo "Hinweis: Paket $pkg nicht installiert"
done
# Schriften fuer Emojis und Symbole im Kiosk (🟢 ⚖ 🏆 ⏻ …): ohne sie zeigt Chromium am Pi nur Kaestchen
for pkg in fonts-noto-color-emoji fonts-symbola; do
  sudo apt-get install -y "$pkg" || echo "Hinweis: Paket $pkg nicht installiert"
done

python3 -m venv "$ROOT/.venv"
source "$ROOT/.venv/bin/activate"
pip install --upgrade pip
pip install -r "$ROOT/requirements.txt"
mkdir -p "$ROOT/data" "$ROOT/logs"

bash "$ROOT/scripts/create_services.sh"
# wage-pi-games nicht: startet nur im Spiele-Modus (der Netzwerkdienst startet und stoppt ihn)
sudo systemctl enable wage-pi-backend wage-pi-network wage-pi-oled wage-pi-leds wage-pi-kiosk wage-pi-screen-save wage-pi-hw-mgmt

# Netzwerk (AP fuer die Waage, WLAN-Liste fuer den USB-Stick): Dienst wage-pi-network
sudo systemctl start wage-pi-network || true

# Cronjob: ESP-Firmware stuendlich automatisch abgleichen
bash "$ROOT/scripts/install_cron.sh"

echo "Installation abgeschlossen"
echo "Start: sudo systemctl start wage-pi-backend wage-pi-network wage-pi-oled wage-pi-leds"
echo "Web:  http://<pi-ip>:8000"

# sudo-Rechte für Update, Dienste, Netzwerk und Herunterfahren (geprüft mit visudo,
# Pfade passend zu diesem System). Gleiches Skript wie für nachträgliche Einrichtung.
sudo bash "$ROOT/scripts/setup_sudoers.sh" wage

# Desktop-Symbole: "Waage-Oberfläche" (Kiosk starten) und "wage-Dienste neu starten"
if [ "$(id -un)" = "wage" ]; then bash "$ROOT/scripts/install_desktop_shortcuts.sh"; else sudo -u wage -H bash "$ROOT/scripts/install_desktop_shortcuts.sh"; fi
echo 'SUBSYSTEM=="backlight", ACTION=="add", RUN+="/bin/chmod 666 /sys/class/backlight/%k/brightness"' | sudo tee /etc/udev/rules.d/99-backlight.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
