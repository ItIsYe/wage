#!/usr/bin/env bash
# Cronjob fuer den ESP-Firmware-Abgleich einrichten (als Benutzer wage).
# Stuendlich statt alle 5 Minuten: neue Firmware gibt es selten, und jeder Lauf fragt GitHub an
# (60 Anfragen pro Stunde frei, die teilt er sich mit der Update-Pruefung).
set -euo pipefail
PI="$(cd "$(dirname "$0")/.." && pwd)"
chmod +x "$PI/scripts/firmware_sync_cron.sh"
mkdir -p "$PI/logs"
CRON_JOB="17 * * * * /bin/bash $PI/scripts/firmware_sync_cron.sh >> $PI/logs/firmware_sync.log 2>&1"
( crontab -l 2>/dev/null | grep -v "firmware_sync_cron" || true; echo "$CRON_JOB" ) | crontab -
echo "Cronjob eingerichtet: ESP-Firmware-Abgleich stuendlich"
