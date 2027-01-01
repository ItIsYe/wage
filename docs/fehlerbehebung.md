# Fehlerbehebung

Die meisten Fragen beantworten **Status → Gesundheit** (Zustand und Neustarts der Dienste, Spannung, Temperatur)
und **Status → Protokolle** (Journal je Dienst, `update.log`, `network.log`) in der Weboberfläche – ohne SSH.

## Pi

| Problem | Lösung |
|---|---|
| Backend startet nicht | `journalctl -u wage-pi-backend -f` |
| Dienst läuft nicht / startet oft neu | Status → Gesundheit (Zustand, Neustarts) und Status → Protokolle für den Dienst |
| LEDs gehen nicht an | `sqlite3 ~/wage/pi/data/wage_pi.sqlite3 "UPDATE app_state SET value='0' WHERE key='led_shutdown';"` dann `sudo systemctl restart wage-pi-leds` |
| OLED nicht erkannt | `i2cdetect -y 1` – Adresse 0x3C prüfen; Typ (SSD1306/SH1106) unter Einstellungen → Bildschirm & Energie |
| Kiosk zeigt alte Version | `sudo systemctl restart wage-pi-kiosk` (das Browser-Profil liegt im Arbeitsspeicher und wird dabei geleert) |
| Netzwerk anwenden schlägt fehl | `journalctl -u wage-pi-network -n 50` bzw. `cat ~/wage/pi/logs/network.log`, dazu `sudo journalctl -u NetworkManager -f` |
| Update schlägt fehl | Status → Protokolle → „Update“, oder `cat ~/wage/pi/logs/update.log`; Reparatur: `WAGE_UPDATE_RESTART_ALL=1 bash pi/scripts/update.sh` |
| Banner „Unterspannung“ | Netzteil mit mehr Leistung bzw. kürzeres/dickeres Kabel; bis dahin senkt der LED-Dienst den Strom selbst |
| Kästchen statt Symbolen am Pi-Bildschirm | `sudo apt install fonts-noto-color-emoji fonts-symbola`, dann `sudo systemctl restart wage-pi-kiosk` |
| Kein Ton | Testton unter Einstellungen → Ton; Audio-Ausgang auf HDMI stellen (`sudo raspi-config` → System Options → Audio) |
| Bildschirm wird schwarz / lässt sich nicht wecken | `journalctl -u wage-pi-screen-save --since today \| grep -E "Bildschirm\|DDC"`; Einstellungen → Bildschirm & Energie zeigt erkannte Touch-Geräte und den DDC-Stand |
| „Im Spiele-WLAN gibt es nur die Spiele“ beim Öffnen der Weboberfläche | Gewollt: aus dem Spiele-WLAN ist sie gesperrt. Zum Einstellen das Gerät ins Haus-WLAN/LAN bringen oder den Pi-Bildschirm nutzen |
| Handy öffnet das Spiel nicht (`ERR_LOCAL_NETWORK_PERMISSION_MISSING`) | Spiele-WLAN neu verbinden, das Anmeldefenster „Im WLAN anmelden“ nutzen; sonst in Android bei Chrome „Geräte in der Nähe“ erlauben. Prüfen: `journalctl -u wage-pi-games \| grep Anmeldefenster` |
| Handy fliegt aus dem Spiel | Kommt von selbst wieder (Lebenszeichen alle 10 s, neu verbinden nach 25 s ohne Antwort); siehe [Spiele](spiele.md#wiederverbinden) |

## Waage

| Problem | Lösung |
|---|---|
| Waage offline (Pi zeigt sie nach 90 s ohne Heartbeat so an) | Steht sie im `wage-net`? Sonst macht sie nach dem Verbindungs-Timeout ihren Fallback-AP `Waage-Config` auf (siehe [Netzwerk](netzwerk.md#waage)) und versucht es alle 60 s erneut |
| „Sendefehler“ auf dem OLED | Ziel falsch eingestellt (Host, Port, Pfad im Webinterface); die Läufe bleiben gepuffert (höchstens 50) |
| Fehler NEGATIVE / Nullpunkt verrutscht | Webinterface → Fehlerreset / neu nullen (vorher nichts auflegen) |
| Immer dieselben Pixel ab einer Stelle dunkel | Verbindungsstellen des Streifens nachlöten; Ring-1-Pixeldiagnose im Webinterface (siehe [Firmware](firmware.md#diagnose)) |
| Neue Firmware läuft nicht richtig | Pi-Seite **Firmware** → „Vorherige Firmware starten“; stürzt sie ab, startet der Bootloader von selbst die vorige (siehe [Sicherheitsnetz](firmware.md#sicherheitsnetz-für-firmware-updates)) |
| Waage reagiert gar nicht mehr | Strom aus/an |
