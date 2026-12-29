#!/usr/bin/env bash
# Wird per Cronjob stuendlich ausgeführt (scripts/install_cron.sh).
# Protokolliert nur Änderungen und Fehler; das Log bleibt unter LOG_MAX_BYTES.
# Prüft ob eine neue ESP-Firmware auf GitHub verfügbar ist und lädt sie automatisch.

set -euo pipefail

API_BASE="http://localhost:8000"
# Wie backend/api_esp_firmware.py
GITHUB_OWNER="${WAGE_GITHUB_OWNER:-ItIsYe}"
GITHUB_REPO="${WAGE_GITHUB_REPO:-wage}"
RELEASE_TAG="${WAGE_ESP_RELEASE_TAG:-esp32-latest}"
LOG_FILE="$(cd "$(dirname "$0")/.." && pwd)/logs/firmware_sync.log"
mkdir -p "$(dirname "$LOG_FILE")"

log() { echo "[$(date -Iseconds)] $*" >> "$LOG_FILE"; }

# Log klein halten (frueher wuchs es mit jeder Pruefung um eine Zeile, ohne Ende)
LOG_MAX_BYTES=262144
if [[ -f "$LOG_FILE" ]] && (( $(stat -c %s "$LOG_FILE" 2>/dev/null || echo 0) > LOG_MAX_BYTES )); then
  tail -n 500 "$LOG_FILE" > "$LOG_FILE.tmp" 2>/dev/null && mv "$LOG_FILE.tmp" "$LOG_FILE" || rm -f "$LOG_FILE.tmp"
fi

# Internet prüfen
if ! ip route show default | grep -q "default"; then
  exit 0                        # kein Internet (z.B. Spiele-Modus): normal, nichts protokollieren
fi

# Welche Firmware liegt tatsächlich im Cache? (Das gecachte Manifest allein sagt das nicht: es kann
# auch ohne firmware.bin dort liegen, z.B. nach einer reinen Versionsabfrage.)
CACHED_VERSION=""
CACHE_INFO=$(curl -sf --max-time 5 "$API_BASE/api/v1/esp-firmware/cache" 2>/dev/null || true)
if [[ -n "$CACHE_INFO" ]]; then
  CACHED_VERSION=$(echo "$CACHE_INFO" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('version','') if d.get('has_firmware') else '')" 2>/dev/null || true)
fi

# Neuestes Manifest direkt von GitHub lesen. Die Download-URL eines Release-Assets leitet per 302
# auf release-assets.githubusercontent.com weiter: ohne -L lieferte curl nichts ("Versions-Abruf fehlgeschlagen").
LATEST=$(curl -sfL --max-time 10 \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/$GITHUB_OWNER/$GITHUB_REPO/releases/tags/$RELEASE_TAG" 2>/dev/null || true)

if [[ -z "$LATEST" ]]; then
  log "GitHub nicht erreichbar — überspringe Sync"
  exit 0
fi

# Asset-URL für manifest.json aus Release holen
MANIFEST_URL=$(echo "$LATEST" | python3 -c "
import sys, json
d = json.load(sys.stdin)
for a in d.get('assets', []):
    if a['name'] == 'manifest.json':
        print(a['browser_download_url'])
        break
" 2>/dev/null || true)

if [[ -z "$MANIFEST_URL" ]]; then
  log "Kein manifest.json im Release — überspringe Sync"
  exit 0
fi

LATEST_VERSION=$(curl -sfL --max-time 20 "$MANIFEST_URL" 2>/dev/null | \
  python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('version',''))" 2>/dev/null || true)

if [[ -z "$LATEST_VERSION" ]]; then
  log "Versions-Abruf fehlgeschlagen"
  exit 0
fi

if [[ "$CACHED_VERSION" == "$LATEST_VERSION" ]]; then
  exit 0                        # bereits aktuell: der Normalfall, nichts protokollieren
fi

log "Neue Version gefunden: $CACHED_VERSION -> $LATEST_VERSION — starte Sync..."
RESULT=$(curl -sf --max-time 120 -X POST "$API_BASE/api/v1/esp-firmware/sync" 2>/dev/null || true)
if [[ -n "$RESULT" ]]; then
  log "Sync erfolgreich: $LATEST_VERSION"
else
  log "Sync fehlgeschlagen"
fi
