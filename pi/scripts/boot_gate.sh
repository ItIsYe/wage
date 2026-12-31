#!/usr/bin/env bash
# Gestaffelter Start beim Booten: wartet, bis der Pi mindestens MIN Sekunden laeuft und die CPU-Last unter LIMIT %
# liegt - hoechstens bis MAX Sekunden nach dem Systemstart. Dienste, die nicht sofort gebraucht werden (LEDs, OLED),
# starten so erst, wenn Backend, Kiosk-Browser und Desktop hochgefahren sind: keine gleichzeitigen Last- und
# Stromspitzen (die LEDs haengen an derselben Versorgung wie der Pi).
#
# Spaeter (Neustart eines Dienstes, Update, Watchdog) wartet es nicht: dann laeuft der Pi laenger als MAX Sekunden.
#
# Aufruf in einer Unit (als ExecStart, nicht ExecStartPre):
#   ExecStart=/bin/bash /home/wage/wage/pi/scripts/boot_gate.sh MIN MAX LIMIT -- <Programm> <Argumente>
# Das Warten geschieht im Hauptprozess des Dienstes, danach ersetzt das Programm das Skript (exec, gleiche PID - fuer
# den systemd-Watchdog wichtig). Als ExecStartPre hielte es den Systemstart auf: multi-user.target wartet auf den
# Start aller seiner Dienste, und Kiosk und Bildschirm-Dienst (nach graphical.target) haetten mitgewartet.
set -u
MIN="${1:-20}"
MAX="${2:-$((MIN + 40))}"
LIMIT="${3:-60}"
shift $(( $# < 3 ? $# : 3 ))
[ "${1:-}" = "--" ] && shift
CMD=("$@")

finish() {
    [ -n "${1:-}" ] && echo "boot_gate: $1"
    if [ "${#CMD[@]}" -gt 0 ]; then
        exec "${CMD[@]}"
    fi
    exit 0
}
UPTIME_FILE="${WAGE_UPTIME_FILE:-/proc/uptime}"   # fuer Tests umstellbar
STAT_FILE="${WAGE_STAT_FILE:-/proc/stat}"

uptime_s() { cut -d. -f1 "$UPTIME_FILE"; }

# CPU-Auslastung in Prozent ueber eine Sekunde (alle Kerne zusammen)
cpu_busy() {
    local _ u n s i w x y z t1 i1 t2 i2
    read -r _ u n s i w x y z _ < "$STAT_FILE"
    t1=$((u + n + s + i + w + x + y + z)); i1=$((i + w))
    sleep 1
    read -r _ u n s i w x y z _ < "$STAT_FILE"
    t2=$((u + n + s + i + w + x + y + z)); i2=$((i + w))
    if [ $((t2 - t1)) -le 0 ]; then echo 0; return; fi
    echo $(( 100 * ((t2 - t1) - (i2 - i1)) / (t2 - t1) ))
}

[ "$(uptime_s)" -ge "$MAX" ] && finish ""         # kein Systemstart (mehr): sofort
while [ "$(uptime_s)" -lt "$MIN" ]; do sleep 1; done
while [ "$(uptime_s)" -lt "$MAX" ]; do
    busy="$(cpu_busy)"
    if [ "$busy" -lt "$LIMIT" ]; then
        finish "Start nach $(uptime_s) s (CPU ${busy} %)"
    fi
done
finish "Start nach $(uptime_s) s (Höchstwartezeit erreicht)"
