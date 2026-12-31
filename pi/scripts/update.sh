#!/usr/bin/env bash
# /home/wage/wage/pi/scripts/update.sh
# Vollständiger Update-Prozess für wage-pi
# Wird vom Pi-Webinterface aufgerufen oder manuell: bash pi/scripts/update.sh

set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PI="$ROOT/pi"
LOG="$PI/logs/update.log"
BACKUP_DIR="$PI/data/backups"
DB="$PI/data/wage_pi.sqlite3"
PY="$PI/.venv/bin/python3"
BRANCH="${WAGE_REPO_BRANCH:-beta}"   # wie backend/api_update.py

mkdir -p "$PI/logs" "$BACKUP_DIR"

log() { echo "[$(date -Iseconds)] $*" | tee -a "$LOG"; }
fail() { log "FEHLER: $*"; exit 1; }

# Update-Zustand für die Weboberfläche in die DB schreiben (gleiche Keys wie backend/api_update.py,
# gemeinsames Modul backend/update_state.py). Fehler hier dürfen das Update nicht abbrechen.
# Aufruf: set_update_state <ui_state> <status> <ui_message> <progress_step> <progress_percent>
set_update_state() {
    (cd "$PI" && "$PY" -m backend.update_state "$@") >/dev/null 2>&1 || true
}

progress() { set_update_state updating "installiere update..." "Pi-Update wird durchgeführt..." "$1" "$2"; }

on_error() {
    local rc=$? line=$1 cmd=$2
    trap - ERR
    log "FEHLER: Update abgebrochen (Zeile $line, Exit-Code $rc): $cmd"
    set_update_state error "update fehlgeschlagen" "Update fehlgeschlagen (Zeile $line: $cmd) – Details in pi/logs/update.log" "Update fehlgeschlagen" 100
    exit "$rc"
}
trap 'on_error $LINENO "$BASH_COMMAND"' ERR

# sudo-Rechte VOR dem Update prüfen: Das Webinterface startet dieses Skript ohne Terminal, sudo kann
# also kein Passwort abfragen. Fehlt die Regel aus install.sh, bricht das Update sonst mitten drin ab.
if [ "$(id -u)" != "0" ]; then
    for c in "systemctl daemon-reload" "install --version"; do
        if ! sudo -n -l $c >/dev/null 2>&1; then
            MSG="sudo-Rechte fehlen für '${c%% *}'. Einmalig auf dem Pi ausführen: sudo bash pi/scripts/setup_sudoers.sh"
            log "FEHLER: $MSG"
            trap - ERR
            set_update_state error "update fehlgeschlagen" "$MSG" "Update fehlgeschlagen" 100
            exit 1
        fi
    done
fi

if [ -z "${WAGE_UPDATE_OLD_COMMIT:-}" ]; then
    log "=== wage-pi Update gestartet ==="

    # === 1. DB-Backup ===
    log "1/7 DB-Backup..."
    progress "DB-Backup..." 10
    if [ -f "$DB" ]; then
        BACKUP="$BACKUP_DIR/wage_pi_$(date +%Y%m%d_%H%M%S).sqlite3"
        # SQLite-Backup-API statt cp: im WAL-Modus stehen die neuesten Laeufe evtl. noch in der -wal-Datei
        # und fehlten in einer einfachen Kopie.
        "$PY" -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" "$DB" "$BACKUP"
        log "  Backup: $BACKUP"
        # Alte Backups aufräumen (max. 10 behalten)
        ls -t "$BACKUP_DIR"/wage_pi_*.sqlite3 2>/dev/null | tail -n +11 | xargs rm -f 2>/dev/null || true
        log "  Alte Backups bereinigt (max. 10)"
    fi

    # === 2. git pull ===
    log "2/7 Code aktualisieren..."
    progress "Code wird aktualisiert..." 20
    cd "$ROOT"
    OLD_COMMIT="$(git rev-parse HEAD)"
    git fetch origin "$BRANCH" 2>&1 | while read l; do log "  git: $l"; done
    git reset --hard "origin/$BRANCH" 2>&1 | while read l; do log "  git: $l"; done
    # Kein "sudo chown": die sudoers-Regel (setup_sudoers.sh) erlaubt nur systemctl und install. Ohne Passwort
    # brach sudo hier ab und das Update wurde nach dem Code-Sync als fehlgeschlagen gemeldet. Das Skript
    # läuft als wage, die Dateien gehören damit ohnehin wage; als root (manueller Aufruf) wird korrigiert.
    if [ "$(id -u)" = "0" ] && id wage >/dev/null 2>&1; then
        chown -R wage:wage "$ROOT" || log "  Warnung: Besitzrechte konnten nicht korrigiert werden"
    fi
    log "  Code aktuell: $(git log --oneline -1)"

    # Die restlichen Schritte mit der GERADE GELADENEN update.sh ausfuehren. Bash liest das laufende
    # Skript aus der alten Datei weiter: neue Schritte (z.B. Desktop-Symbole) liefen sonst erst beim
    # uebernaechsten Update.
    log "  Weiter mit der aktualisierten update.sh"
    exec env WAGE_UPDATE_OLD_COMMIT="$OLD_COMMIT" bash "$PI/scripts/update.sh"
fi
OLD_COMMIT="$WAGE_UPDATE_OLD_COMMIT"
cd "$ROOT"

# Was hat sich seit dem letzten Stand geaendert? (Fuer Pakete und Neustarts: nur das Noetige tun.)
# WAGE_UPDATE_RESTART_ALL=1: alles neu installieren/starten (z.B. zur Reparatur von Hand).
changed() {
    [ "${WAGE_UPDATE_RESTART_ALL:-0}" = "1" ] && return 0
    git cat-file -e "${OLD_COMMIT}^{commit}" 2>/dev/null || return 0   # alter Stand unbekannt: alles
    ! git diff --quiet "$OLD_COMMIT" HEAD -- "$@"
}

# === 3. Python-Pakete ===
log "3/7 Python-Pakete aktualisieren..."
progress "Python-Pakete werden aktualisiert..." 35
# Nur wenn sich requirements.txt seit der letzten ERFOLGREICHEN Installation geaendert hat (Pruefsumme in
# pi/data): pip braucht auf dem Pi auch ohne Aenderung 10-20 s. Scheiterte ein Update vorher, wird nachgeholt.
REQ_SUM_FILE="$PI/data/.requirements.sha256"
REQ_SUM="$(sha256sum "$PI/requirements.txt" | cut -d' ' -f1)"
if [ "${WAGE_UPDATE_RESTART_ALL:-0}" != "1" ] && [ -f "$REQ_SUM_FILE" ] && [ "$(cat "$REQ_SUM_FILE")" = "$REQ_SUM" ]; then
    log "  requirements.txt unverändert – übersprungen"
    PIP_CHANGED=0
else
    # Ohne --upgrade: installiert nur Fehlendes und gepinnte Versionen. --upgrade zog bei jedem Update
    # ungepinnte Pakete (z.B. numpy) hoch - langsam auf dem Pi und ein unnötiges Risiko.
    "$PI/.venv/bin/pip" install -q -r "$PI/requirements.txt" 2>&1 | tail -5 | while read l; do log "  pip: $l"; done
    echo "$REQ_SUM" > "$REQ_SUM_FILE"
    log "  Pakete aktuell"
    PIP_CHANGED=1
fi

# === 4. Systemd Services installieren ===
log "4/7 Systemd Services aktualisieren..."
progress "Dienste werden installiert..." 60
SERVICES=(wage-pi-backend wage-pi-network wage-pi-games wage-pi-leds wage-pi-oled wage-pi-kiosk wage-pi-screen-save wage-pi-hw-mgmt)
UNITS_CHANGED=""
for svc in "${SERVICES[@]}"; do
    SVC_FILE="$PI/systemd/${svc}.service"
    if [ -f "$SVC_FILE" ]; then
        # Nur geaenderte Units installieren (spart daemon-reload und zeigt, welcher Dienst neu muss)
        if ! cmp -s "$SVC_FILE" "/etc/systemd/system/${svc}.service"; then
            sudo install -m 0644 "$SVC_FILE" /etc/systemd/system/
            UNITS_CHANGED="$UNITS_CHANGED $svc"
            log "  Installiert: ${svc}.service"
        fi
    fi
done
[ -n "$UNITS_CHANGED" ] || log "  Units unverändert"
sudo systemctl daemon-reload

# Nicht mehr vorhandene Services deaktivieren
for f in /etc/systemd/system/wage-pi-*.service; do
    [ -e "$f" ] || continue
    SVC_NAME="$(basename "$f")"
    if [ ! -f "$PI/systemd/$SVC_NAME" ]; then
        log "  Entfernt veralteter Service: $SVC_NAME"
        sudo systemctl stop "$SVC_NAME" 2>/dev/null || true
        sudo systemctl disable "$SVC_NAME" 2>/dev/null || true
        sudo -n rm -f "$f" 2>/dev/null || log "  Hinweis: $f bitte manuell löschen (sudo rm)"
    fi
done
sudo systemctl daemon-reload

# === 5. Netzwerk ===
# Das Netzwerk verwaltet der Dienst wage-pi-network (network/service.py, oben installiert). Er entfernt
# den alten NM-Dispatcher selbst und uebernimmt die bisherigen Einstellungen.
log "5/7 Netzwerk: Dienst wage-pi-network"
progress "Netzwerkdienst..." 70

# Cronjob Firmware-Abgleich (stuendlich; aeltere Installationen liefen alle 5 Minuten)
if [ "$(id -u)" = "0" ]; then
    sudo -u wage -H bash "$PI/scripts/install_cron.sh" >/dev/null 2>&1 || log "  Hinweis: Cronjob nicht aktualisiert"
else
    bash "$PI/scripts/install_cron.sh" >/dev/null 2>&1 || log "  Hinweis: Cronjob nicht aktualisiert"
fi

# Desktop-Symbole (Waage-Oberfläche starten, Dienste neu starten) für den Desktop-Benutzer wage
if [ "$(id -u)" = "0" ]; then
    sudo -u wage -H bash "$PI/scripts/install_desktop_shortcuts.sh" >/dev/null 2>&1 \
        && log "  Desktop-Symbole aktualisiert" || log "  Hinweis: Desktop-Symbole konnten nicht angelegt werden"
else
    bash "$PI/scripts/install_desktop_shortcuts.sh" >/dev/null 2>&1 \
        && log "  Desktop-Symbole aktualisiert" || log "  Hinweis: Desktop-Symbole konnten nicht angelegt werden"
fi

# === 6. DB-Migration und Config-Defaults ===
log "6/7 DB-Migration..."
progress "Datenbank wird migriert..." 80
"$PI/.venv/bin/python3" -c "
import sys; sys.path.insert(0, '$PI')
from backend.database import init_db
from backend.config_migration import ensure_config_defaults
init_db()
ensure_config_defaults()
print('  Migration abgeschlossen')
" 2>&1 | while read l; do log "$l"; done

# === 7. Services neu starten ===
log "7/7 Services neu starten..."
progress "Dienste werden neu gestartet..." 90
for svc in "${SERVICES[@]}"; do
    [ "$svc" = "wage-pi-games" ] && continue
    sudo systemctl enable "$svc" 2>/dev/null || true
done
# Der Spieldienst startet nicht mehr beim Booten, sondern nur im Spiele-Modus (Netzwerkdienst)
sudo systemctl disable wage-pi-games 2>/dev/null || true
# Nur Dienste neu starten, deren Code (oder Unit, oder die Python-Pakete) sich geaendert hat - vorher startete jedes
# Update alle neu: LEDs ~20 s dunkel, OLED leer, Bildschirm-Dienst mit neuer Schonzeit, laufende Spiele beendet.
# Ein Dienst, der nicht laeuft, wird immer gestartet.
paths_for() {
    case "$1" in
        # je Dienst: eigener Ordner und alles, was er importiert (tests/test_services.py prueft das)
        wage-pi-backend)     echo "pi/backend pi/common pi/leds pi/network pi/frontend/templates" ;;
        wage-pi-leds)        echo "pi/leds pi/common pi/backend/config.py" ;;
        wage-pi-oled)        echo "pi/oled pi/common pi/backend/config.py" ;;
        wage-pi-screen-save) echo "pi/screen pi/common" ;;
        wage-pi-network)     echo "pi/network pi/common" ;;
        wage-pi-games)       echo "pi/games pi/common pi/backend" ;;
        wage-pi-kiosk)       echo "pi/scripts/kiosk_start.sh" ;;
        wage-pi-hw-mgmt)     echo "pi/scripts/hw_power_mgmt.sh" ;;
    esac
}
needs_restart() {
    local svc="$1"
    case " $UNITS_CHANGED " in *" $svc "*) return 0 ;; esac
    # Pakete geaendert: alle Python-Dienste (der Kiosk braucht dann keinen Neustart)
    if [ "$PIP_CHANGED" = "1" ] && [ "$svc" != "wage-pi-kiosk" ] && [ "$svc" != "wage-pi-hw-mgmt" ]; then
        return 0
    fi
    # shellcheck disable=SC2046
    changed $(paths_for "$svc")
}
# Das Backend zuletzt: Wird das Update über die Weboberfläche gestartet, läuft dieses Skript als Kindprozess des
# Backends (gleiche systemd-Control-Group) und wird beim Neustart des Backends mit beendet. Deshalb erst alle anderen
# Dienste neu starten und den Erfolg festhalten, dann das Backend ohne Warten (--no-block).
# Der Kiosk-Browser zeigt gerade den Update-Fortschritt an: ihn neu zu starten würde die Seite schließen, bevor
# "Update abgeschlossen" erscheint. Daher nur, wenn sich am Kiosk etwas geändert hat.
RESTART_BACKEND=0
RESTARTED=()        # neu gestartete Dienste: laufen sie danach wirklich?
FAILED=()
restart_svc() {     # $1 = Dienst, $2 = Text fuers Protokoll
    if sudo systemctl restart "$1" 2>/dev/null; then
        log "  $2: $1"
        RESTARTED+=("$1")
    else
        log "  Warnung: $1 konnte nicht gestartet werden"
        FAILED+=("$1")
    fi
}
for svc in "${SERVICES[@]}"; do
    if [ "$svc" = "wage-pi-backend" ]; then
        needs_restart "$svc" && RESTART_BACKEND=1
        continue
    fi
    # Spieldienst: laeuft nur im Spiele-Modus - nur neu starten, wenn er gerade laeuft
    if [ "$svc" = "wage-pi-games" ]; then
        if systemctl is-active --quiet "$svc" && needs_restart "$svc"; then
            restart_svc "$svc" "Restarted"
        fi
        continue
    fi
    # (Kiosk und hw-mgmt ausgenommen: den Kiosk beendet man absichtlich, um den Pi-Desktop zu sehen)
    if [ "$svc" != "wage-pi-kiosk" ] && [ "$svc" != "wage-pi-hw-mgmt" ] && ! systemctl is-active --quiet "$svc"; then
        restart_svc "$svc" "Gestartet (lief nicht)"
    elif needs_restart "$svc"; then
        restart_svc "$svc" "Restarted"
    else
        log "  Unverändert, kein Neustart: $svc"
    fi
done

# Laufen die neu gestarteten Dienste wirklich? (ein Dienst kann starten und gleich wieder abstuerzen)
if [ ${#RESTARTED[@]} -gt 0 ]; then
    sleep 5
    for svc in "${RESTARTED[@]}"; do
        systemctl is-active --quiet "$svc" || { log "  Warnung: $svc läuft nach dem Neustart nicht"; FAILED+=("$svc"); }
    done
fi
if [ ${#FAILED[@]} -gt 0 ]; then
    log "=== Update installiert, aber nicht gestartet: ${FAILED[*]} ==="
    FINAL=(error "update mit fehlern" "Update installiert, aber nicht gestartet: ${FAILED[*]} – siehe Status → Gesundheit und pi/logs/update.log" "Update mit Fehlern")
else
    log "=== Update abgeschlossen ==="
    FINAL=(success "update erfolgreich" "Update abgeschlossen" "Update abgeschlossen")
fi
log "Commit: $(git log --oneline -1)"

trap - ERR
if [ "$RESTART_BACKEND" = "1" ] || ! systemctl is-active --quiet wage-pi-backend; then
    # update.sh gehoert zum Backend und endet mit dessen Neustart: das Ergebnis meldet das neu gestartete Backend
    # (backend.update_state.finish_pending) - erst dann ist das Update wirklich abgeschlossen.
    (cd "$PI" && "$PY" -m backend.update_state --pending "${FINAL[@]}" 100) >/dev/null 2>&1 || true
    set_update_state updating "installiere update..." "Weboberfläche startet neu …" "Weboberfläche startet neu …" 97
    log "  Restart (ohne Warten): wage-pi-backend"
    if ! sudo systemctl restart --no-block wage-pi-backend 2>/dev/null; then
        log "  Warnung: wage-pi-backend konnte nicht neu gestartet werden"
        FAILED+=("wage-pi-backend")
        set_update_state error "update mit fehlern" "Update installiert, aber nicht gestartet: ${FAILED[*]} – siehe pi/logs/update.log" "Update mit Fehlern" 100
    fi
else
    log "  Backend unverändert, kein Neustart"
    set_update_state "${FINAL[@]}" 100
fi
