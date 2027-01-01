# Raspberry Pi: Aufbau, Installation, Update

## Aufbau

```
Waage (ESP32) ── HTTP POST /api/v1/runs, Heartbeat alle 30 s ──▶ Pi (FastAPI + SQLite)
Waage ◀── Firmware-Update: lädt /api/v1/esp-firmware/latest.bin vom Pi
Pi ──▶ Waage nur auf Knopfdruck: Neustart, WLAN-Umzug bei geändertem wage-net
Pi fragt keine Messwerte ab – gemessen und ausgewertet wird auf der Waage
```

Auf dem Pi laufen getrennte Dienste (unten), die sich über `app_state` in der Datenbank abstimmen: Backend und
Weboberfläche, Netzwerk, Spieldienst, LED-Rahmen, OLED, Bildschirm/Energiesparen und der Kiosk-Browser.
Werte, die sich oft ändern und nach einem Neustart ohnehin neu entstehen (Energiesparzustand, erkannte
Eingabegeräte, Strombegrenzung der LEDs, Live-Bild der LEDs), liegen als kleine Dateien im Arbeitsspeicher
(`/dev/shm/wage-*.json`, `common/ramfile.py`) statt in der Datenbank – das schont die SD-Karte.

## Dienste

| Dienst | Aufgabe |
|---|---|
| `wage-pi-backend` | FastAPI-Backend und Weboberfläche, Port 8000 (gunicorn, 2 Worker) |
| `wage-pi-network` | Netzwerk: AP für die Waage, WLAN des USB-Sticks, Spiele-WLAN (läuft als root) |
| `wage-pi-games` | Spielleiter für die Minispiele (Port 8001, ein Prozess; im Spiele-WLAN auch Port 80 fürs Anmeldefenster). Läuft nur im Spiele-Modus: der Netzwerkdienst startet ihn beim Einschalten und stoppt ihn 15 s nach dem Zurückschalten |
| `wage-pi-leds` | WS2812B-LED-Rahmen (läuft als root): Muster je Zustand (25 Bilder/s), Spiel-Lichter, Testlicht, Strombegrenzung (bei Unterspannung automatisch gesenkt) |
| `wage-pi-oled` | OLED-Infoanzeige (I2C) |
| `wage-pi-kiosk` | Chromium-Kiosk-Browser auf dem Pi-Bildschirm (mit Ton) |
| `wage-pi-screen-save` | Energiesparmodus (entscheidet auch für LEDs und OLED; Schwarzbild oder aus, Dimmen per DDC/CI, Wecken per Touch) + Auto-Shutdown |
| `wage-pi-hw-mgmt` | Hardware-Power-Management (beim Booten und nach jedem Update): CPU-Takt, Bluetooth aus, USB-Stromsparen aus (kein USB-Gerät geht in den Ruhezustand; wieder einschaltbar mit `WAGE_USB_AUTOSUSPEND=1`); setzt beim Start das Abschalt-Signal der LEDs (`led_shutdown`) zurück und zählt den Start als letzte Bedienung |

### Startreihenfolge beim Booten

Ziel: schnell einsatzbereit, aber keine gleichzeitigen Last- und Stromspitzen (die LEDs hängen an derselben
Versorgung wie der Pi).

| Schritt | Dienst | Wann |
|---|---|---|
| 1 | `wage-pi-hw-mgmt` | gleich nach dem Grundsystem (Prozessortakt, Bluetooth aus, USB wach) |
| 2 | NetworkManager (Waage-WLAN `wage-net` verbindet sich selbst), `wage-pi-network` | sofort |
| 3 | `wage-pi-backend` | sofort nach dem Netzwerk – wartet **nicht** auf `network-online.target` (das wartete, bis auch der USB-Stick im Haus-WLAN war, bis zu 30–60 s) |
| 4 | `wage-pi-kiosk`, `wage-pi-screen-save` | sobald der Desktop läuft (der Kiosk wartet, bis das Backend antwortet) |
| 5 | `wage-pi-oled` | gestaffelt: ab 10 s nach dem Start, sobald die CPU-Last unter 70 % fällt, spätestens nach 40 s |
| 6 | `wage-pi-leds` | gestaffelt: ab 20 s, sobald die CPU-Last unter 60 % fällt, spätestens nach 60 s; dann 2 s Hochdimmen |
| – | `wage-pi-games` | gar nicht beim Booten, nur im Spiele-Modus |
| – | Tagessicherung | 3 Minuten nach dem Start des Backends |

Die Staffelung macht `scripts/boot_gate.sh`: es steht in `ExecStart` vor dem eigentlichen Programm, wartet im Dienst
selbst und startet dann das Programm (als `ExecStartPre` hielte es den Systemstart und damit den Kiosk auf). Startet
ein Dienst später neu (Update, Watchdog, „Dienste neu starten“), wartet er nicht – die LEDs sind dann sofort wieder an.
Wie lange der Start gedauert hat und wann jeder Dienst lief, steht unter **Status → Gesundheit**
(„Start dauerte“, Spalte „Start nach Boot“).

LEDs, OLED und Bildschirm-Dienst werden von systemd überwacht (`WatchdogSec`, 90 s bzw. bei LEDs/OLED 120 s inkl.
Wartezeit beim Booten): meldet sich ihre Hauptschleife so lange nicht (z. B. hängender I2C-Bus oder LED-Treiber),
startet systemd den Dienst neu. Wie oft das passiert ist, steht unter **Status → Gesundheit** (Spalte „Neustarts“).

## Installation

```bash
cd pi
bash scripts/install.sh
```

Setzt voraus: Raspberry Pi OS (Desktop mit labwc/Wayland), NetworkManager, Python 3.11+, Benutzer `wage` mit dem
Repo unter `/home/wage/wage` (die systemd-Units verweisen auf diesen Pfad). Installiert außerdem `wlopm`/`wlr-randr`
(Bildschirm aus), `ddcutil` (Monitor-Helligkeit) und die Schriften `fonts-noto-color-emoji`/`fonts-symbola` (Emojis
im Kiosk), richtet die Dienste, die sudo-Regeln, den stündlichen Abgleich der Waagen-Firmware (Cronjob) und die
Desktop-Symbole ein. Das Update spielt keine Systempakete ein – fehlt eines auf einem älteren Pi, einmal per
`sudo apt install …` nachinstallieren.

Einmalig nach der Installation (Boot-Optimierungen in `config.txt`, vorher wird eine Kopie angelegt):
```bash
sudo bash pi/scripts/setup_boot_config.sh
sudo reboot
```

## Update

Über die Weboberfläche: **Einstellungen → Update → Nach Updates prüfen**. Der Pi holt den Stand von `beta`.

Das Update läuft als `pi/scripts/update.sh`: DB-Sicherung, Code-Abgleich, Pakete, Dienste, Migration,
Neustart der Dienste (Backend zuletzt). Es tut nur das Nötige:
- Python-Pakete nur, wenn sich `requirements.txt` seit der letzten erfolgreichen Installation geändert hat,
- systemd-Units nur, wenn sie sich geändert haben,
- neu gestartet werden nur Dienste, deren Code, Unit oder Pakete sich geändert haben (z. B. bleiben die LEDs an und
  ein laufendes Spiel bestehen, wenn nur die Weboberfläche neu ist); ein Dienst, der nicht läuft, wird gestartet.
  Der Kiosk startet nur neu, wenn sich am Kiosk etwas geändert hat.

Am Ende zeigt die Oberfläche **Update abgeschlossen**, unter „Letztes Update“ steht **update erfolgreich**.
Danach prüft das Update, ob die neu gestarteten Dienste wirklich laufen; startet einer nicht (oder stürzt gleich ab),
heißt es **Update mit Fehlern** mit dem Namen des Dienstes. Startet das Update das Backend neu, meldet erst das neu
gestartete Backend „Update abgeschlossen“ (bis dahin: „Backend startet neu …“).
Die Datenbank in `pi/data/` ist nicht im Repo und wird nie überschrieben.

Alles neu installieren und starten (Reparatur von Hand): `WAGE_UPDATE_RESTART_ALL=1 bash pi/scripts/update.sh`.

Oder von Hand (gleicher Ablauf wie in der Weboberfläche):
```bash
cd ~/wage
git fetch origin beta && git reset --hard origin/beta
bash pi/scripts/update.sh
```

### Was ein Update auslöst

Die Oberfläche erkennt Änderungen in `pi/backend`, `pi/common`, `pi/network`, `pi/games`, `pi/frontend`, `pi/oled`,
`pi/leds`, `pi/screen`, `pi/scripts`, `pi/systemd` sowie `pi/requirements.txt` und `pi/README.md`. Änderungen
außerhalb davon (z. B. nur `wage-esp32/` oder `docs/`) lösen bewusst kein Pi-Update aus.
Die Firmware der Waage wird getrennt aktualisiert (siehe [Firmware](firmware.md#update-per-ota)).

## sudo-Rechte

`install.sh` (über `scripts/setup_sudoers.sh`) legt die Regeln für den Benutzer `wage` an:
```
/etc/sudoers.d/wage-update    → sudo systemctl, sudo install   (Update, Dienste)
/etc/sudoers.d/wage-shutdown  → sudo shutdown, sudo reboot
/etc/sudoers.d/wage-network   → sudo nmcli (WLAN-Scan)
```
Netzwerk- und LED-Dienst laufen ohnehin als root. Das Update braucht keine weiteren Rechte; Schritte, für die
eine Regel fehlt, werden übersprungen und im `update.log` vermerkt. Nachträglich einrichten:
`sudo bash pi/scripts/setup_sudoers.sh wage`.

## Zeitzone

Zeiten werden in UTC gespeichert. Statistik („Heute“, Tagesverlauf) und Oberfläche verwenden die lokale Zeit; die
Zeitzone der Statistik ist `Europe/Berlin` und lässt sich mit der Umgebungsvariable `WAGE_PI_TIMEZONE` ändern.
