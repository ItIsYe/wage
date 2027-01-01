# wage-pi

Raspberry Pi Backend — empfängt Läufe vom ESP32, speichert sie in SQLite und stellt Webinterface, Pi-Bildschirm
(Kiosk mit Ton), LED-Rahmen, OLED und den Spiele-Modus (Minispiele mit Handys) bereit.

## Architektur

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

## Services

| Service | Aufgabe |
|---|---|
| `wage-pi-backend` | FastAPI Backend (gunicorn, 2 Worker) |
| `wage-pi-network` | Netzwerk: AP für die Waage, WLAN des USB-Sticks (läuft als root) |
| `wage-pi-games` | Spielleiter für die Minispiele (Port 8001, ein Prozess; im Spiele-WLAN auch Port 80 fürs Anmeldefenster). Läuft nur im Spiele-Modus: der Netzwerkdienst startet ihn beim Einschalten und stoppt ihn 15 s nach dem Zurückschalten |
| `wage-pi-leds` | WS2812B LED-Rahmen (läuft als root): Muster je Zustand (25 Bilder/s), Spiel-Lichter, Testlicht, Strombegrenzung (bei Unterspannung automatisch gesenkt) |
| `wage-pi-oled` | OLED Info-Display (I2C) |
| `wage-pi-kiosk` | Chromium Kiosk-Browser auf dem Pi-Bildschirm (mit Ton) |
| `wage-pi-screen-save` | Energiesparmodus (entscheidet auch für LEDs und OLED; Schwarzbild oder aus, Dimmen per DDC/CI, Wecken per Touch) + Auto-Shutdown |
| `wage-pi-hw-mgmt` | Hardware Power-Management (Boot und nach jedem Update): CPU-Takt, Bluetooth aus, USB-Stromsparen aus (kein USB-Gerät geht in den Ruhezustand; wieder einschaltbar mit `WAGE_USB_AUTOSUSPEND=1`) |

### Startreihenfolge beim Booten

Ziel: schnell einsatzbereit, aber keine gleichzeitigen Last- und Stromspitzen (die LEDs hängen an derselben
Versorgung wie der Pi).

| Schritt | Dienst | Wann |
|---|---|---|
| 1 | `wage-pi-hw-mgmt` | gleich nach dem Grundsystem (Prozessortakt, Bluetooth aus, USB wach) |
| 2 | NetworkManager (Waage-WLAN `wage-net` verbindet sich selbst), `wage-pi-network` | sofort |
| 3 | `wage-pi-backend` | sofort nach dem Netzwerk – wartet **nicht** mehr auf `network-online.target` (das wartete, bis auch der USB-Stick im Haus-WLAN war, bis zu 30–60 s) |
| 4 | `wage-pi-kiosk`, `wage-pi-screen-save` | sobald der Desktop läuft (der Kiosk wartet, bis das Backend antwortet) |
| 5 | `wage-pi-oled` | gestaffelt: ab 10 s nach dem Start, sobald die CPU-Last unter 70 % fällt, spätestens nach 40 s |
| 6 | `wage-pi-leds` | gestaffelt: ab 20 s, sobald die CPU-Last unter 60 % fällt, spätestens nach 60 s; dann 2 s Hochdimmen |
| – | `wage-pi-games` | gar nicht beim Booten, nur im Spiele-Modus |
| – | Tagessicherung | 3 Minuten nach dem Start des Backends |

Die Staffelung macht `scripts/boot_gate.sh`: es steht in `ExecStart` vor dem eigentlichen Programm, wartet im Dienst
selbst und startet dann das Programm (als `ExecStartPre` hielte es den Systemstart und damit den Kiosk auf). Startet ein Dienst später neu (Update,
Watchdog, „Dienste neu starten“), wartet er nicht – die LEDs sind dann sofort wieder an (früher jedes Mal 20 s dunkel).
Wie lange der Start gedauert hat und wann jeder Dienst lief, steht unter **Status → Gesundheit des Pi**
(„Start dauerte“, Spalte „Start nach Boot“).

LEDs, OLED und Bildschirm-Dienst werden von systemd überwacht (`WatchdogSec`, 90 s bzw. bei LEDs/OLED 120 s inkl.
Wartezeit beim Booten): meldet sich ihre Hauptschleife so lange nicht (z. B. hängender I2C-Bus oder LED-Treiber), startet systemd den Dienst neu. Wie oft das passiert ist, steht
unter **Status → Gesundheit des Pi** (Spalte „Neustarts“).

## Installation

```bash
cd pi
bash scripts/install.sh
```

Setzt voraus: Raspberry Pi OS (Desktop mit labwc/Wayland), NetworkManager, Python 3.11+. Installiert außerdem
`wlopm`/`wlr-randr` (Bildschirm aus), `ddcutil` (Monitor-Helligkeit) und die Schriften `fonts-noto-color-emoji`/
`fonts-symbola` (Emojis im Kiosk). Das Update spielt keine Systempakete ein – fehlt eines auf einem älteren Pi,
einmal per `sudo apt install …` nachinstallieren.

Einmalig nach der Installation (Boot-Optimierungen):
```bash
sudo bash pi/scripts/setup_boot_config.sh
sudo reboot
```

## Update

Über das Webinterface: **Einstellungen → Update → Nach Updates prüfen**.

Das Update läuft als `pi/scripts/update.sh`: DB-Backup, Code-Sync, Pakete, Dienste, Migration,
Neustart der Dienste (Backend zuletzt). Es tut nur das Nötige:
- Python-Pakete nur, wenn sich `requirements.txt` seit der letzten erfolgreichen Installation geändert hat,
- systemd-Units nur, wenn sie sich geändert haben,
- neu gestartet werden nur Dienste, deren Code, Unit oder Pakete sich geändert haben (z. B. bleiben die LEDs an und
  ein laufendes Spiel bestehen, wenn nur die Weboberfläche neu ist); ein Dienst, der nicht läuft, wird gestartet.
  Der Kiosk startet nur neu, wenn sich am Kiosk etwas geändert hat.

Alles neu installieren und starten (Reparatur von Hand): `WAGE_UPDATE_RESTART_ALL=1 bash pi/scripts/update.sh`.
Am Ende zeigt die Oberfläche **Update abgeschlossen**, unter „Letztes Update" steht **update erfolgreich**.
Danach prüft das Update, ob die neu gestarteten Dienste wirklich laufen; startet einer nicht (oder stürzt gleich ab),
heißt es **Update mit Fehlern** mit dem Namen des Dienstes. Startet das Update das Backend neu, meldet erst das neu
gestartete Backend „Update abgeschlossen“ (bis dahin: „Weboberfläche startet neu …“).
Die Datenbank in `pi/data/` ist nicht im Repo und wird nie überschrieben.

Oder manuell (gleicher Ablauf wie im Webinterface):
```bash
cd ~/wage
git fetch origin beta && git reset --hard origin/beta
bash pi/scripts/update.sh
```

## Update-Umfang

Die GUI erkennt Änderungen in `pi/backend`, `pi/common`, `pi/network`, `pi/games`, `pi/frontend`, `pi/oled`, `pi/leds`, `pi/screen`, `pi/scripts`, `pi/systemd` sowie `requirements.txt` und `README.md` im `pi/`-Ordner.
Änderungen außerhalb davon (z. B. nur `wage-esp32/`) lösen bewusst kein Pi-Update aus.
Der LED-Service läuft als `root` (Zugriff auf `/dev/mem` für rpi_ws281x).

## Hardware

| Komponente | Anschluss |
|---|---|
| WS2812B LED-Rahmen | GPIO 18, eine Kette über 4 Ringe (Ring 2 und 3 in je 3 Abschnitte geteilt); Pixelbereiche je Abschnitt unter **Einstellungen → LEDs**, Vorgabe 80+80+82+82 = 324 Pixel |
| OLED | I2C Bus 1, Adresse 0x3C (SSD1306 oder SH1106 – Typ unter **Einstellungen → Bildschirm & Energie** wählen) |
| Touchscreen | DSI (Abschalten über `/sys/class/backlight/*`) oder HDMI: im Energiesparmodus Schwarzbild (Vorgabe, Monitor und Touch bleiben an) oder Monitor aus per `wlopm`/`wlr-randr` unter Wayland (Ausgang optional über `WAGE_PI_DISPLAY_OUTPUT`, z. B. `HDMI-A-1`) |
| Touch-Input | evdev, alle Touch-, Maus- und Tastaturgeräte gleichzeitig (DSI-ft5x06 oder USB-Touch des HDMI-Monitors); Dienst läuft mit Gruppe `input` |
| Monitor-Helligkeit | DDC/CI über HDMI (`ddcutil`, Dienst mit Gruppe `i2c`) – im Schwarzbild auf 0, beim Aufwachen zurück |
| Lautsprecher | im HDMI-Monitor (Audio-Ausgang auf HDMI stellen) |
| WLAN | eingebaut: AP `wage-net` für die Waage; USB-WLAN-Stick: Haus-WLAN bzw. im Spiele-Modus das Spiele-WLAN |
| Schriften | `fonts-noto-color-emoji` (Emojis) und `fonts-symbola` (Symbole) – ohne sie zeigt der Kiosk-Browser Kästchen statt 🟢 ⚖ 🏆 usw.; nachinstallieren: `sudo apt install fonts-noto-color-emoji fonts-symbola`, dann `sudo systemctl restart wage-pi-kiosk` |

## Ordnerstruktur

```
pi/
├── backend/        FastAPI, API-Endpoints, DB, Gesundheit/Protokolle (api_health), Sicherung (api_backup)
├── common/         gemeinsam für Backend und Dienste: app_state lesen/schreiben (state), Zustandsdateien im
│                   Arbeitsspeicher (ramfile), gemeinsamer Energiesparzustand (power), Gesundheitswerte (health),
│                   Zeitstempel/IP/Watchdog (runtime), Betriebsart (mode), Ton (sound), Live-Bild der LEDs (ledlive)
├── frontend/       Jinja2-Templates + CSS/JS: core.js (alle Seiten: API, Status-Stream, Kiosk) und je Seite
│                   page-*.js; sounds.js: Töne für den Pi-Bildschirm
├── games/          Spieldienst (Minispiele): Räume, Beitritt, Spielbildschirm, Handy-Seite, Anmeldefenster (portal.py),
│                   Spiele mit der Waage (scale_base, scale_wheel, scale_duel, scale_bet, scale_relay)
├── network/        Netzwerkdienst (Waage-WLAN, WLAN des Sticks, Spiele-WLAN, DNS fürs Anmeldefenster)
├── leds/           LED-Service, Muster (effects.py), Pixelpositionen (layout.py), Rahmen-Modelle (models/),
│                   Strombegrenzung (power_limit.py), Unterspannung (undervoltage.py)
├── oled/           OLED-Service
├── screen/         Bildschirm-Dienst: Energiesparen + Auto-Shutdown (screen_save), Ein/Aus (display),
│                   Helligkeit per DDC/CI (ddc), Touch/Maus/Tastatur (inputwatch)
├── scripts/        Install, Update, Kiosk, Netzwerk
├── systemd/        Service-Dateien
├── tools/          Entwickler-Werkzeuge (z.B. STEP-Modell → LED-Daten), laufen nicht auf dem Pi
├── data/           SQLite (wage_pi.sqlite3) — nicht im Repo
└── logs/           Logs — nicht im Repo
```

## API-Endpunkte

| Methode | Pfad | Beschreibung |
|---|---|---|
| GET | `/api/v1/health` | Health-Check |
| POST | `/api/v1/runs` | Lauf empfangen (von der Waage) |
| POST | `/api/v1/runs/heartbeat` | Heartbeat der Waage (alle 30 s; offline nach 90 s ohne) |
| POST | `/api/v1/runs/batch` | mehrere Läufe auf einmal |
| POST | `/api/v1/runs/manual` | Lauf von Hand eintragen |
| GET | `/api/v1/runs` | Läufe abrufen |
| GET/PUT/DELETE | `/api/v1/runs/{id}` | einzelnen Lauf ansehen, ändern, löschen |
| GET | `/api/v1/runs/export/csv` | CSV-Export (UTF-8 mit BOM, Formeln entschärft, mit `boot_id` und `measured_at`) |
| GET/POST | `/api/v1/persons` | Personen; `PUT`/`DELETE /api/v1/persons/{id}`, `POST …/{id}/activate` = aktive Person |
| GET | `/api/v1/stats` | Statistik |
| GET | `/api/v1/status` | System-Status, dazu `kiosk` (Betriebsart, Schwarzbild, Ton) und `warnings` (Gesundheit) |
| GET | `/api/v1/status/stream` | SSE Live-Stream (alle Seiten; gesendet wird bei Änderung, verglichen alle 2 s) |
| GET/POST | `/api/v1/config/network` | Netzwerk-Konfiguration |
| GET | `/api/v1/config/network/scan` | WLAN-Scan |
| POST | `/api/v1/config/network/apply` | Netzwerk anwenden; `GET …/status`, `GET …/action` = Stand |
| POST | `/api/v1/config/network/wifi` | WLAN für den USB-Stick speichern; `PUT`/`DELETE …/wifi/{id}`, `POST …/wifi/{id}/connect`, `POST …/wifi/disconnect`, `POST …/wifi/test` |
| GET/POST | `/api/v1/config/leds` | Pixel gesamt (`pi_led_total`), Pixelbereiche je Ring-Abschnitt (`pi_led_segments`), Helligkeiten, Muster je Zustand (`led_states`) |
| GET | `/api/v1/config/leds/model` | Rahmen-Modell (Umrisse, LED-Abschnitte), Liste der Abschnitte und Muster |
| POST | `/api/v1/config/leds/layout` | Pixelpositionen und Fehler für eine (noch nicht gespeicherte) Zuordnung |
| POST | `/api/v1/config/leds/preview` | Vorschau-Bilder eines Musters, Spiele-Lichts oder Testlichts |
| GET | `/api/v1/config/leds/live` | Was die LEDs gerade zeigen (vom LED-Dienst) |
| POST/DELETE | `/api/v1/config/leds/test` | Testlicht bzw. Muster-Vorschau an den echten LEDs (Bereiche, Abschnitt, Pixel suchen, `preview`) an/aus |
| GET/POST | `/api/v1/config/hardware` | OLED-Drehung und -Typ, Energiesparmodus, Auto-Shutdown, Bildschirm (`screen_off_mode` Schwarzbild/aus, `screen_ddc_dim`), erkannte Eingabegeräte |
| POST | `/api/v1/screen/wake` | Berührung auf dem Schwarzbild (Kiosk) |
| POST | `/api/v1/screen/activity` | Bedienung am Pi-Bildschirm (Kiosk meldet Berührungen höchstens alle 20 s) |
| GET | `/api/v1/screen/diagnostics` | Eingabegeräte laut Kernel mit Einordnung, Bildschirm-Zeilen der Boot-Konfiguration |
| GET/POST | `/api/v1/config/sound` | Ton am Pi-Bildschirm (an/aus, Lautstärke, Bereiche) |
| POST | `/api/v1/config/sound/test` | Testton am Pi-Bildschirm |
| GET/POST | `/api/v1/mode` | Betriebsart `scale`/`games` (Spiele-Modus) mit Spiele-WLAN und Raumcode (Seite „Spiele“) |
| GET | `/api/v1/mode/qr.svg` | QR-Codes (Spiele-WLAN, Spielseite) |
| POST | `/api/v1/mode/games-wifi` | Name/Passwort/Band des Spiele-WLANs |
| POST | `/api/v1/scale/restart` | Waage neu starten (nicht mitten in einer Messung, nicht während Firmware-Update/WLAN-Umzug) |
| GET | `/api/v1/scale/restart/status` | Hat sich die Waage nach dem Neustart zurückgemeldet? (neue Boot-ID) |
| GET/POST | `/api/v1/system/debug-mode` | Debug-Modus |
| POST | `/api/v1/system/shutdown` | Pi herunterfahren |
| POST | `/api/v1/system/reboot` | Pi neu starten |
| POST | `/api/v1/system/restart-services` | wage-Dienste neu starten (`restart-all`: alle inkl. Kiosk) |
| GET | `/api/v1/system/kiosk` | Kiosk-Zustand; `POST …/kiosk/stop` = zum Pi-Desktop, `…/kiosk/start` = zurück |
| POST | `/api/v1/system/health/ack` | Hinweise im Banner quittieren (bis zum Neustart) |
| GET | `/api/v1/system/health` | Gesundheit: Temperatur, Unterspannung/Drosselung, Speicher, SD-Karte, Datenbank, LED-Strom, Zustand und Neustarts der Dienste, Hinweise |
| GET | `/api/v1/system/logs` | Protokoll eines Dienstes (`service=leds…`, `lines`, `errors_only`) aus dem Journal bzw. `update.log`/`network.log` |
| GET | `/api/v1/system/backup` | Sicherungen (SD-Karte, USB-Stick), letzte automatische Sicherung |
| GET | `/api/v1/system/backup/download` | aktuellen Stand als Datei herunterladen (`?with_secrets=1`: mit WLAN-Passwörtern); `GET …/backup/file/{name}` = gespeicherte Sicherung |
| POST | `/api/v1/system/backup/usb` | auf den USB-Stick sichern; `POST …/backup/local` = auf die SD-Karte |
| POST | `/api/v1/system/backup/restore` | Sicherung einspielen (Datei als Body; vorher wird der jetzige Stand gesichert) |
| GET | `/api/v1/system/update/status` | Stand des Pi-Updates; `POST …/update/check` = prüfen |
| POST | `/api/v1/system/update/apply` | Pi-Code aktualisieren |
| GET | `/api/v1/esp-firmware/manifest` | Neueste Waagen-Firmware laut GitHub-Release |
| GET | `/api/v1/esp-firmware/cache` | Welche ESP-Firmware liegt im Pi-Cache? |
| POST | `/api/v1/esp-firmware/sync` | ESP-Firmware von GitHub laden (SHA256 gegen das Manifest geprüft) |
| GET | `/api/v1/esp-firmware/latest.bin` | Firmware für das OTA-Update der Waage |

Swagger UI: `http://<Pi-IP>:8000/docs`

## Weboberfläche

Eine Oberfläche für Pi-Bildschirm (1024 × 600, Kiosk), Laptop und Handy (`frontend/`):
- **Seitenleiste** mit *Betrieb* (Übersicht, Läufe, Statistik, Personen, Spiele) und *System* (Status, Einstellungen,
  Waage = Weboberfläche der Waage, Firmware = OTA-Update der Waage). Auf schmalen Bildschirmen (Pi-Bildschirm) eine
  schmale Leiste mit Symbol und kurzem Text; auf dem Handy unten eine Leiste (Übersicht, Läufe, Personen, Statistik,
  *Mehr* öffnet das ganze Menü). Der Zustand der Waage steht immer unten in der Seitenleiste bzw. oben.
- **Übersicht:** letzter Lauf groß mit Verlauf der letzten Läufe, Waage und aktive Person, Kennzahlen von heute,
  letzte Läufe. Zeiten in Sekunden (3,624 s).
- **Läufe:** Filter wirken sofort; Person und Notiz direkt in der Zeile ändern – „Speichern“ erscheint nur in
  geänderten Zeilen. **Status** und **Einstellungen** sind in Reiter geteilt (der gewählte Reiter steht in der
  Adresse, z.B. `/status#backup`, `/config#update`).
- Rückmeldungen erscheinen unten als kurze Einblendung. Gestaltung: `static/style.css` (Farben/Abstände als
  CSS-Variablen), Symbole als SVG in `templates/base.html`, Schrift Inter liegt bei (`static/fonts`, OFL – auch
  ohne Internet; der Spieldienst liefert sie unter derselben Adresse aus).

## Netzwerk

Das Netzwerk verwaltet der Dienst `wage-pi-network` (`pi/network/`). Die Oberfläche speichert nur
Einstellungen; erst **Jetzt anwenden** übernimmt sie. Der Dienst prüft beim Start und alle 30 s,
ob alles so läuft wie angewendet, und korrigiert nur, was abweicht.

### Modi
- **Nur Waage-WLAN:** AP `wage-net` auf dem eingebauten WLAN. Internet nur über LAN-Kabel.
- **Waage-WLAN + WLAN über USB-Stick:** AP wie oben, zusätzlich verbindet sich der USB-Stick
  mit dem ausgewählten WLAN. Fehlt der Stick, läuft der AP trotzdem.

Einen Modus ohne AP gibt es nicht mehr: die Waage erreicht den Pi (und ihre Updates) nur über den AP.

### Waage-WLAN (AP)
- SSID `wage-net`, Pi-IP `192.168.50.1`, 2,4 GHz (der ESP32 kann nur 2,4 GHz), WPA2-PSK
- Waage: statische IP `192.168.50.100`, API-Ziel `http://192.168.50.1:8000/api/v1/runs`
- **DHCP automatisch:** `.150–.199`, nie über der IP der Waage (aus deren Heartbeat) oder des AP
- **Kanal automatisch:** 1, 6 oder 11 – der freieste laut Scan (über den Stick). Gewählt wird nur,
  wenn der AP ohnehin neu startet; der bisherige Kanal bleibt, solange kein anderer deutlich freier ist
- Der AP wird nur neu gestartet, wenn sich an ihm etwas ändert oder er ausgefallen ist. Lädt die
  Waage gerade eine Firmware (`/api/v1/esp-firmware/latest.bin`), wartet eine AP-Änderung, bis sie fertig ist
- Die Profile hängen an der festen MAC der Adapter (wlan0/wlan1 tauschen je nach Boot-Reihenfolge)
- **Name/Passwort ändern:** Ist die Waage online und hat die aktuelle Firmware, zieht sie mit um: Pi merkt die neuen
  Daten bei der Waage vor (Prüfsumme), stellt den AP um und wartet bis zu 3 Minuten auf ihre Meldung. Dann Freigabe –
  sonst stellen Pi (sofort) und Waage (nach 5 Minuten) von selbst auf die alten Daten zurück. Ist die Waage aus, hat
  sie eine alte Firmware oder ändert sich die IP, geht die Änderung nur mit ausdrücklicher Bestätigung; die Waage muss
  danach über ihren Fallback-AP umgestellt werden

### WLAN für den USB-Stick
- Unter **Einstellungen → Netzwerk → WLAN für den USB-Stick**: gespeicherte WLANs im Dropdown, **Verbinden** / **Trennen**,
  **Bearbeiten**, **Löschen**; neue WLANs über das Formular darunter (mit Scan) speichern
- Der Stick ist immer nur mit dem ausgewählten WLAN verbunden (nur dieses bekommt ein NetworkManager-Profil).
  Ist es weg, versucht er es weiter – er wechselt nicht von selbst zu einem anderen
- Auswahl und Änderungen am ausgewählten WLAN gelten sofort (nur der Stick – vorgemerkte AP-Änderungen bleiben vorgemerkt)
- **Verbindung testen** probiert Zugangsdaten auf dem Stick aus, ohne zu speichern (bis ca. 45 s, der Stick ist so lange
  getrennt; danach wird die vorige Verbindung wiederhergestellt). Meldet IP und ob Internet erreichbar ist
- Passwörter: alle Tastaturzeichen außer Umlauten und ß (WPA2-Standard), auch `#`, `!`, `+`, `;`

### Wo die WLAN-Passwörter stehen
- Passwörter von Waage-WLAN und Haus-WLANs stehen **nicht in der Datenbank**, sondern in `pi/data/secrets.json`
  (nur für den Benutzer `wage` lesbar, 0600; daneben `secrets.json.bak` mit dem vorigen Stand). In der Datenbank steht
  nur, dass eins gesetzt ist. So sind sie in keiner Sicherung (Herunterladen, USB-Stick, Kopien vor Updates).
- Gespeichert und angewendet sind getrennt (`settings` / `applied`): ein neues Passwort gilt erst nach **Jetzt anwenden**.
- Beim ersten Start nach dem Update verschiebt der Pi vorhandene Passwörter aus der Datenbank dorthin und bereinigt
  die Datenbankdatei (VACUUM). Das passiert auch beim Wiederherstellen einer älteren Sicherung (deren Passwörter gelten).
- Fehlt `secrets.json` (und die `.bak`), holt der Netzwerkdienst die Passwörter aus den installierten
  NetworkManager-Profilen zurück; den AP baut er nie mit leerem Passwort um.
- **Verbindung testen** gibt das Passwort über eine Datei im Arbeitsspeicher (`/dev/shm`, 0600) an den Netzwerkdienst,
  der sie nach dem Lesen löscht.
- Das Passwort des **Spiele-WLANs** bleibt in der Datenbank (es ist ohnehin öffentlich: QR-Code auf OLED und Bildschirm).
- Nicht auf eine ältere Version zurückwechseln: die liest die Passwörter nur aus der Datenbank (dort sind sie leer).

### Fremde WLAN-Profile
WLAN-Profile, die nicht vom Dienst stammen (z. B. `preconfigured` vom Raspberry Pi Imager), verbinden
sich nicht mehr automatisch, damit sie dem AP oder dem Stick nicht in die Quere kommen.

## Spiele (Minispiele)

Der Pi ist entweder **Waage** (Standard) oder **Spielleiter**. Umschalten unter **Spiele → Spiele-Modus starten**.

- **Pi-Bildschirm**: springt auf den Spielbildschirm (`http://localhost:8001/host`) mit Raumcode, QR-Codes,
  Spielerliste und Spieleauswahl; „Spiele-Modus beenden“ führt zurück zur Waage. Geleitet wird das Spiel nur
  vom Pi-Bildschirm aus (zum Ausprobieren am Laptop: `WAGE_GAMES_HOST_ANY=1` für den Dienst).
- **Spieler**: Handy ins Spiele-WLAN (QR-Code 1), Spiel öffnen (QR-Code 2 bzw. `http://192.168.60.1:8001`),
  Raumcode und Namen eingeben. Höchstens 10 Spieler; bricht das WLAN weg, geht es mit gleichem Namen weiter.
  **Wiederverbinden** (Bildschirm aus, WLAN weg): Das Handy schickt alle 10 s ein Lebenszeichen und verbindet sich
  neu, wenn 25 s nichts vom Pi kam; beim Aufwachen prüft es sofort (wieder drin nach ein paar Sekunden). Der Pi
  schließt die tote alte Verbindung im Hintergrund, statt bis zu 20 s darauf zu warten. Ist der Zugang im Browser
  weg (z.B. Anmeldefenster neu geöffnet), erkennt der Pi im Spiele-WLAN dasselbe Handy an seiner MAC-Adresse
  (ARP-Tabelle, nur im Speicher; nicht im Haus-WLAN, wo Repeater MACs teilen können): Name und Code stehen schon im
  Formular, und es bekommt seinen Platz samt Punkten sofort zurück. Ein
  anderes Gerät bekommt einen belegten Namen erst, wenn der Spieler getrennt ist. Die Spielerkacheln am
  Bildschirm zeigen lange Namen zweizeilig (4 je Reihe); kein Raster der Spiele wird breiter als der Bildschirm.
  **Anmeldefenster:** Nach dem Verbinden mit dem Spiele-WLAN öffnen Handys das Spiel meist von selbst im Fenster
  „Im WLAN anmelden“ (wie in einem Hotel-WLAN; sonst über die Benachrichtigung). Das umgeht die Sperre neuerer
  Android-Versionen, die Chrome ohne Berechtigung „Geräte in der Nähe“ nicht ins lokale Netz lassen
  (`ERR_LOCAL_NETWORK_PERMISSION_MISSING`). Technik: Der dnsmasq des Spiele-WLANs beantwortet die Prüf-Adressen
  der Handys mit dem Pi (`network/captive.py`), der Spieldienst leitet auf Port 80 zum Spiel weiter (`games/portal.py`).
  Die beiden QR-Codes stehen auch während des Spiels klein in der unteren Leiste des Spielbildschirms (für
  Nachzügler) und im Spiele-Modus oben auf der Seite **Spiele** der Weboberfläche.
- **Spiele-WLAN**: Im Spiele-Modus macht der USB-Stick ein eigenes WLAN auf (Name/Passwort unter **Spiele**,
  Standard `Wage-Spiele` mit Zufallspasswort). Band umschaltbar: **5 GHz** (Standard, Kanal 36, stört die Waage nicht;
  klappt 5 GHz nicht, weicht der Pi auf 2,4 GHz aus) oder **2,4 GHz** für ältere Handys (Kanal weit weg von dem der Waage).
  Im Spiele-WLAN gibt es **nur die Spiele**: Handys dort erreichen die Weboberfläche (Port 8000) und die
  Waage-Konfiguration nicht – sie sehen „Im Spiele-WLAN gibt es nur die Spiele“ mit einem Knopf zum Spiel
  (`backend/games_guard.py`, gesperrt nach Adresse 192.168.60.0/24). Pi-Bildschirm, Waage und Geräte im
  Haus-WLAN/LAN sind davon nicht betroffen. Läuft das Spiele-WLAN nicht und die Gäste spielen über das Haus-WLAN,
  greift die Sperre nicht (dort ist nicht zu unterscheiden, wer Gast ist).
  Ein Stick sendet immer nur auf einem Band.
  Das Haus-WLAN ist so lange getrennt. Kann der Stick kein eigenes WLAN, bleibt er im Haus-WLAN und die Spieler
  kommen darüber. Aus dem Waage-WLAN wird niemand ins Spiel gelassen.
- **Waage**: misst im Spiele-Modus weiter, Läufe werden gespeichert. Nach einem Neustart des Pi ist er wieder Waage.
- **Anleitung**: Jedes Spiel hat eine kurze Anleitung (Ablauf, Punkte, wer gewinnt). Am Pi-Bildschirm über den
  Knopf „Anleitung“ beim Einstellen vor dem Start und unten links im laufenden Spiel, am Handy über den Knopf oben
  rechts, solange ein Spiel läuft. Die Texte stehen in `games/catalog.py` (`RULES`, abrufbar unter `/api/rules`);
  ein Test prüft, dass die Punktzahlen darin zu den Spielen passen.
- **Quiz & Schätzfragen**: Einstellungen vor dem Start (5/10/15/20 Fragen, 15/20/30 s, gemischt/nur Auswahl/nur
  Schätzen). Auswahlfrage: richtig 500 Punkte + bis zu 500 fürs Tempo. Schätzfrage: nach Nähe 1000/750/500/300,
  danach 200; exakt getroffen +250. Die Frage endet früher, wenn alle geantwortet haben; die Auflösung geht nach
  12 s von selbst weiter. Punkte kommen beim Zurückkehren in die Gesamtwertung des Raums.
  Fragenkatalog: `pi/games/data/quiz_de.json` (bei Auswahlfragen steht die richtige Antwort vorn).
- Neues Spiel: Klasse auf Basis von `games/engine.py` (Helfer dort: `ranking`, `option`, `pick_fresh`,
  `sync_events` für Stand nach dem Verbinden), Eintrag in `games/catalog.py` (samt Anleitung in `RULES`), Ansicht für Bildschirm und Handy in
  `games/static/host-*.js` und `play-*.js` (gemeinsame Helfer in `common.js`; `host.js`/`play.js` sind Lobby,
  Verbindung und Verteilung auf die Spiele).
- **4 gewinnt / Tic-Tac-Toe**: zwei Spieler am Handy (vor dem Start auswählen, sonst zufällig), alle anderen
  schauen am Bildschirm zu. 1 Runde oder Best of 3, wer anfängt wechselt. 30 s pro Zug, danach Zufallszug.
  Punkte: Rundensieg 500, Unentschieden je 200, Sieger des Duells +500.
- **Stadt-Land-Fluss**: Buchstabe auf dem Bildschirm, alle schreiben am Handy (Kategorien klassisch oder Party,
  3/5/8 Runden, 60/90/120 s). Wer alles ausgefüllt hat, ruft „Stopp“ → noch 10 s für alle. Danach wird je Kategorie
  **abgestimmt**: Der Bildschirm zeigt die Kategorie, alle tippen am Handy die fremden Antworten an, die raus
  sollen. Raus ist eine Antwort, wenn mehr als die Hälfte der anderen Spieler der Runde sie rauswählt (Gleichstand =
  bleibt); falscher Anfangsbuchstabe ist automatisch raus. Mit „Fertig“ melden die Spieler, dass sie durch sind
  (der Bildschirm zeigt „3/4 fertig“), weiter geht es am Bildschirm. Die Spielleitung kann per Antippen
  umentscheiden, das gilt dann vor der Abstimmung. Punkte: einzige gültige Antwort 20, einmalige 10, doppelte 5.
  **Tippfehler:** Antworten, die sich nur durch einen Tippfehler unterscheiden (ab 5 Buchstaben ein Buchstabe anders,
  zu viel, zu wenig oder vertauscht: Tulpe/Tullpe, Tübingen/Tübigen), zählen als doppelt; an der Variante steht
  „≈ wie Tulpe“, und „nicht gleich“ trennt sie wieder (z.B. Hamburg/Homburg). Bei Land, Tier, Beruf, Essen und
  Getränk schlägt ein Offline-Wörterbuch (pyspellchecker, Deutsch) sehr nahe Korrekturen vor („Tippfehler? →
  Elefant“); das ändert keine Punkte, abgestimmt wird wie bisher. Bei Städten, Flüssen, Namen, Promis
  und Marken kein Wörterbuch (es kennt zu wenige Eigennamen und schlägt dort Unsinn vor). Das Wörterbuch lädt beim
  Start des Spiels im Hintergrund.
- **Montagsmaler**: Einer wählt aus 3 Wörtern und malt am Handy, das Bild erscheint live auf dem Bildschirm, die
  anderen raten am Handy (Groß/Klein, Umlaute und ein Tippfehler werden verziehen; „knapp daneben“ sieht nur der
  Ratende). Buchstaben-Hinweise bei halber und Dreiviertel-Zeit. Punkte: Rater 100 + bis zu 300 fürs Tempo,
  Maler 50 je richtigem Rater. Wortliste: `pi/games/data/montagsmaler_de.json`.
- **Schiffe versenken**: Duell zu zweit (8×8 schnell oder 10×10 klassisch). Flotte am Handy zufällig aufstellen
  („Neu würfeln“, dann „Bereit“), Treffer = nochmal schießen, 30 s pro Schuss. Der Bildschirm zeigt nur Schüsse und
  versenkte Schiffe, erst am Ende die ganze Flotte. Sieger 1000 Punkte.
- **Kombi-Spiele mit der Waage** (Pi ist Waage und Spielleiter): Vor dem ersten Kombi-Spiel wählt jeder am Handy
  seine Person der Waage oder legt sich neu an – gilt für den ganzen Abend. Das Spiel stellt die Person an der
  Waage ein und wartet auf ihren nächsten Lauf (Status „ok“); der Lauf landet ganz normal in Läufen und
  Bestenliste. Am Ende ist wieder die vorher aktive Person eingestellt.
  - **Glücksrad**: dreht sich auf dem Bildschirm und bestimmt, wer an die Waage muss (alle oder die 3 Letzten der
    Gesamtwertung), zeigt die Zeit und ob es eine neue Bestzeit ist. Keine Spielpunkte. Wer seinen Lauf gemacht hat,
    kommt nicht mehr aufs Rad, bis alle dran waren; dann beginnt von selbst eine neue Runde mit allen
    („Die 3 Letzten“: die 3 mit den wenigsten Punkten unter denen, die noch nicht dran waren). Übersprungene bleiben
    drauf. Gemerkt wird das nur, solange das Glücksrad läuft.
  - **Waagen-Duell**: zwei Spieler messen nacheinander, der Schnellere bekommt 500 Punkte (gleich schnell je 200).
    Wer nicht kommt, kann übersprungen werden.
- **Wer würde eher …?** (ab 3 Spielern): Frage auf dem Bildschirm, alle stimmen am Handy für einen Mitspieler
  (auch für sich selbst, änderbar bis zur Auflösung). 5/10/15 Fragen, 15/20/30 s. Wer mit der Mehrheit stimmt,
  bekommt 100 Punkte (bei Gleichstand zählen alle Meistgenannten). Am Ende: wer am häufigsten genannt wurde.
  Fragen: `pi/games/data/werwuerde_de.json`.
- **Reaktions-Buzzer**: „Achtung“ (LEDs pink pulsierend), nach 2–6 s zufällig das Startsignal – Bildschirm,
  LEDs und Handys werden grün. Punkte nach Reihenfolge 300/200/150/100/50, Fehlstart (zu früh gedrückt) −100
  (Gesamtpunkte nie unter 0). Gemessen wird am Pi; die Laufzeit des WLANs zu jedem Handy wird per Ping gemessen
  und abgezogen, damit ein langsameres Handy keinen Nachteil hat. 5/10/15 Runden.
- **Zeit-Wette** (Kombi mit der Waage): reihum muss einer an die Waage (jeder einmal, bevor jemand zweimal dran
  ist), alle anderen tippen vorher seine Zeit (Bestzeit und letzte Zeit stehen als Hinweis dabei). Nächster
  Tipp 300, zweiter 200, dritter 100; auf 0,1 s genau +200. „Anderer Läufer“, wenn jemand nicht kann. 3/5/10 Läufe.
- **Bluff-Quiz**: kuriose Frage, jeder schreibt am Handy eine glaubhafte falsche Antwort (wer aus Versehen die
  richtige schreibt, muss sich etwas anderes ausdenken), dann wählen alle die echte Antwort (die eigene Lüge ist
  gesperrt). Richtig 500, je reingefallenem Mitspieler 250 für den Lügner. Bei wenigen Spielern mischt der Pi
  eigene Lügen dazu. 5/8/12 Fragen, 45/60/90 s zum Lügen. Fragen: `pi/games/data/bluff_de.json`.
- **Undercover** (ab 4 Spielern): alle sehen am Handy (antippen) dasselbe geheime Wort, die Undercover ein
  ähnliches. Reihum sagt jeder **laut** ein Hinweiswort (Reihenfolge auf dem Bildschirm), dann „Abstimmen“ –
  wer die meisten Stimmen hat, fliegt raus und seine Rolle wird gezeigt (Gleichstand: niemand). Bürger gewinnen,
  wenn alle Undercover raus sind (je 300), die Undercover, sobald sie nicht mehr in der Unterzahl sind (je 500).
  1 oder 2 Undercover (2 ab 7 Spielern). Wortpaare: `pi/games/data/undercover_de.json`.
- **Tabu** (ab 4 Spielern): zwei Teams, zufällig aufgeteilt, vor dem Start „Neu mischen“. Reihum erklärt einer
  (startet am Handy), sein Team rät laut. Der Erklärer sieht Begriff und verbotene Wörter und tippt „Erraten“ /
  „Weiter“; das andere Team sieht dieselbe Karte und drückt „Tabu!“. Erraten +1, Tabu −1. Der Bildschirm zeigt die
  aktuelle Karte nicht (das ratende Team schaut hin). Am Ende 100 Punkte je Teampunkt für jedes Mitglied.
  60/90/120 s pro Zug, jeder 1× oder 2×. Karten: `pi/games/data/tabu_de.json`.
- **Heiße Kartoffel**: jede Runde eine Kategorie mit Anfangsbuchstaben (z. B. „Tier mit B“). Wer die Bombe hat,
  tippt ein Wort; der Pi prüft Anfangsbuchstaben und ob es schon genannt wurde, dann springt die Bombe zufällig
  weiter. Ob es zur Kategorie passt, entscheidet die Runde („Letztes Wort ungültig“ am Bildschirm schickt die Bombe
  zurück). Die Zündschnur ist zufällig (kurz 20–40 s, mittel 30–60 s, lang 45–90 s), die LEDs pulsieren immer
  schneller. Beim Knall geht der Halter leer aus, alle anderen +100, dazu +20 je Wort. 3/5/8 Runden.
- **Team-Staffel** (Kombi mit der Waage): Personen zuordnen, dann zwei Teams (zufällig, „Neu mischen“).
  Abwechselnd misst jeder einmal (oder zweimal); es gewinnt das Team mit der besseren **Durchschnittszeit**
  (fair bei ungleich großen Teams): je 500 Punkte, die schnellste Einzelzeit +200. „Überspringen“, wenn jemand
  nicht kann (zählt dann nicht).
- **Werwolf** (5–10 Spieler): der Pi ist Erzähler, die Rollen stehen geheim am Handy (antippen): Werwölfe (1, ab
  7 Spielern 2), Seherin, Hexe, Jäger, Rest Dorfbewohner. **Nacht**: alle tippen gleichzeitig – Werwölfe wählen ein
  Opfer (sehen die Wahl des Rudels), die Seherin prüft einen Spieler, alle anderen geben einen Verdacht ab, der
  nicht zählt (so verrät niemand durch Tippen seine Rolle). Danach heilt oder vergiftet die Hexe (je einmal), die
  anderen tippen „Weiter“. **Morgen**: Tote werden mit Rolle verkündet; stirbt der Jäger, nimmt er jemanden mit.
  **Tag**: Diskussion am Tisch, dann „Abstimmen“ am Handy (Mehrheit scheidet aus, Gleichstand niemand). Das Dorf
  gewinnt ohne Werwölfe, die Werwölfe, sobald sie nicht mehr in der Unterzahl sind; je 500 Punkte. LEDs nachts blau.
- **LEDs im Spiele-Modus** (Helligkeit „Spiele“ unter **Einstellungen → LEDs**): Lobby lila-türkiser
  Verlauf rund um den Rahmen; läuft die Zeit (Frage, Zug, Malen, Schreiben), zeigt jeder Ring einen Bogen, der von
  unten zur Mitte oben hin kürzer wird (grün → blau → pink, die letzten 5 s blinkend); weißer Blitz, der bei
  Auflösung/Rundenende von vorne nach hinten durch die Ringe läuft; Glücksrad = bremsendes Lauflicht rund um den
  Rahmen; Bombe blau → pink immer schneller pulsierend, Knall (weiß, pink nachglühend) von der Mitte nach außen; türkises Pulsieren = jemand muss an die Waage; bunte Funken zum Endstand. Die grüne Welle
  nach einem Lauf entfällt im Spiele-Modus (das Spiel zeigt das Ergebnis). Sternenhimmel/Power-Save gibt es dann nicht.
- **OLED im Spiele-Modus**: wechselt alle 4 s zwischen QR-Code Spiele-WLAN (mit Name und Passwort), QR-Code
  Spielseite mit Raumcode und einer Textseite mit großem Raumcode und Adresse. Bleibt an, solange der Modus läuft.
- Der Spieldienst schreibt dafür `games_light` und `games_join` in `app_state`; LED- und OLED-Dienst lesen sie
  (`pi/games/lights.py`, `pi/leds/game_lights.py`, `pi/oled/games_screen.py`).

## LED-Status

| Zustand | Muster (Vorgabe, unter **Einstellungen → LEDs** wählbar) |
|---|---|
| Pi startet | Weiß hochdimmen (fest) |
| Waage online | Regenbogen rund um den Rahmen |
| Waage offline | Atmen in Lila |
| Nach einem Lauf (5 s) | Welle rundum in Grün |
| Power-Save | Sternenhimmel wie an der Waage (wenige Sterne aus je 3 Pixeln, gedämpft in sanften Farben, leicht flimmernd) |
| Fehler (DB nicht lesbar) | Pink (fest) |
| Spiele-Modus | Lila/türkis, Countdown-Bogen, Lauflicht, Funken (siehe [Spiele](#spiele-minispiele)) |
| Testlicht | Erstes Pixel weiß, Verlauf in Laufrichtung (aus der LED-Konfiguration, max. 2 min) |

Farben: Das Gehäuse ist kupferfarben, Rot-, Orange- und Gelbtöne gehen darauf unter. Die festen Farben (Offline,
Fehler, Spiel-Lichter) sind deshalb kühle Töne; frühere Vorgaben (Offline gelb), die nie geändert wurden, werden
beim Start ersetzt. Regenbogen, Sternenhimmel und Party-Funken nutzen weiter alle Farben.

Muster zur Auswahl: Regenbogen, Regenbogen-Tiefe (vorne → hinten), Atmen, Dauerlicht, Welle rundum, Tiefenwelle,
Rundlauf (drei kreisende Punkte, Ring für Ring versetzt), Füllstand (unten → oben), Scanner (links ↔ rechts),
Sternenhimmel, Aus. Muster mit Farbe nehmen die Farbe des Zustands.

Die Seite zeigt, welcher Zustand gerade an den LEDs läuft (Zeile „aktiv“) – Änderungen an anderen Zeilen sieht
man am Rahmen nur über „▶ Vorschau“ oder wenn der Zustand eintritt. Drosselt die Strombegrenzung gerade die
Helligkeit, steht das mit Soll- und Ist-Wert dabei (höhere Regler bringen dann erst mit höherem Grenzwert mehr
Licht). Ungespeicherte Änderungen zeigt eine Leiste am unteren Rand (Speichern / Verwerfen).

Ruhige Animationen: Die Strombegrenzung dimmt atmende und wandernde Muster als Ganzes (gerechnet wird mit dem
hellsten Bild der letzten 15 s) statt sie oben abzuschneiden. Die Helligkeit rechnet der LED-Dienst selbst auf die
Farben, mit Zwischenstufen, die über die Pixel verteilt werden (Dithering) – so wird es auch bei wenig Helligkeit
stufenlos heller und dunkler. Der Dienst zeichnet in festem Takt (12,5 Bilder/s, Power-Save wie die Waage alle 120 ms) und läuft
mit etwas Vorrang (`Nice=-5`).

Helligkeiten: Jeder Zustand (Waage online, Waage offline, Nach einem Lauf, Power-Save, Spiele, Boot, Fehler) hat
einen eigenen Regler, der die Helligkeit des Streifens direkt festlegt (0–255); die Farben des Musters laufen voll.
Die globale Helligkeit gilt nur noch für das Testlicht. (Früher wurden Offline, Power-Save und Fehler zusätzlich
mit der globalen Helligkeit malgenommen – mit den Vorgaben war der Sternenhimmel dadurch unsichtbar.)
Beim Sternenhimmel entspricht der Regler „Power-Save“ ≈ 23 der Waage (dort 90 % Standby-Helligkeit); Vorgabe 23.

## LED-Rahmen (3D-Modell)

Die Effekte wissen, wo jedes Pixel sitzt: `pi/leds/models/v42.json` beschreibt den Rahmen (Front, Heck, vier
LED-Ringe hintereinander, Ringe 2 und 3 mit Lücken). Unter **Einstellungen → LEDs**:

- **3D-Ansicht** (ziehen = drehen, Mausrad/zwei Finger = zoomen): *Live* zeigt, was die LEDs gerade zeigen,
  *Vorschau* ein gewähltes Muster oder Spiele-Licht, *Zuordnung* das Testlicht-Muster. Mit „Vorschau auch an den
  LEDs“ (Standard an) zeigen die echten LEDs während der Vorschau dasselbe Muster mit den gerade eingestellten
  Werten (Muster, Farbe, Helligkeit, Zuordnung – auch ungespeichert); beim Verlassen der Vorschau oder der Seite
  kehren sie zum normalen Muster zurück (spätestens nach 30 s).
- **Pixel je Ring / Abschnitt** als Baum: Ring 1, Ring 2 mit Abschnitt 1–3 darunter, Ring 3 mit Abschnitt 1–3,
  Ring 4 (Nummern wie im CAD `COB_<ring>_<abschnitt>`). Je Eintrag **Start** und **Ende** (erste und letzte
  Pixelnummer, durchgehend über die ganze Kette gezählt, 1 = erstes Pixel am Pi), dazu die Richtung (von vorne
  gesehen) und bei den ganzen Ringen der Startpunkt (Anteil des Umlaufs, 0 % = rechts Mitte). Angesteuert werden nur
  die Pixel zwischen Start und Ende; Pixel dazwischen bleiben aus (zum Ausklammern den nächsten Start später setzen).
  Ein leerer Start schlägt das vorige Ende + 1 vor. **Pixel gesamt** ergibt sich aus dem höchsten Ende.
  Überschneidungen werden angezeigt und nicht gespeichert.
- Ein Klick auf einen Abschnitt im Modell wählt ihn aus, beim ganzen Ring setzt ein zweiter Klick dort den Startpunkt.
- **Testen** (je Abschnitt), **Ring testen** (alle Abschnitte eines Rings) und **Alle Abschnitte testen**: an den
  echten LEDs leuchten genau die eingetragenen Pixel, auch vor dem Speichern – Pixel „Start“ weiß, der Rest in der
  Farbe des Abschnitts; nochmal drücken = aus, geänderte Zahlen werden sofort übernommen. Die 3D-Ansicht
  („Zuordnung“) zeigt dasselbe an der Stelle, an der das Modell die Pixel vermutet. **Pixel suchen**: eine Nummer
  leuchtet weiß (davor rot, danach grün), auch wenn sie ausgeklammert ist.
- Vorgabe ohne Einstellung: Pixel pro Streifen (80,80,82,82) = Pixel pro Ring, auf die Abschnitte nach Länge
  verteilt, Reihenfolge Ring 1 → Ring 4, im Uhrzeigersinn.
- Ältere Stände (Pixel pro Streifen + Ring je Streifen) werden beim ersten Öffnen in Bereiche je Abschnitt umgerechnet.

Neue Modell-Version (z.B. V43): STEP-Datei mit denselben Teilenamen (`COB_<ring>_<abschnitt>` für die
LED-Hüllräume, `*_Front`, `*_Heck`) auf einem Entwicklungsrechner umrechnen und als JSON einchecken:

```bash
pip install cadquery-ocp
python pi/tools/step_to_led_model.py V43_LED_intern.step pi/leds/models/v43.json --name V43
```

## Pi-Desktop und Dienste

- **Zum Pi-Desktop:** Status → Steuerung → „Pi-Bildschirm“ → *Zum Pi-Desktop* beendet die Waage-Oberfläche (Kiosk);
  darunter erscheint der normale Pi-Desktop. Von Handy/Laptop aus lässt sich der Kiosk dort auch wieder starten.
- **Zurück zur Oberfläche:** Symbol **Waage-Oberfläche** auf dem Desktop (oder im Startmenü).
- **Dienste neu starten:** Symbol **wage-Dienste neu starten** auf dem Desktop oder Status → Steuerung → *Dienste neu starten*
  (LEDs, OLED, Bildschirmschoner, Backend; der Pi bleibt an). Gleiches Skript: `pi/scripts/restart_services.sh`.
- **Erreichbar unter:** Status → Adressen & Geräte → *Oberfläche erreichbar unter* listet die Adresse je Netz (LAN, WLAN über den
  USB-Stick, Waage-WLAN). Der QR-Code auf dem OLED zeigt die erste (LAN vor Haus-WLAN vor Waage-WLAN).
- **Gesundheit des Pi:** Status → *Gesundheit des Pi*: Spannung (Unterspannung jetzt / seit dem Start), Temperatur,
  Drosselung, Arbeitsspeicher, SD-Karte, Datenbankgröße, Laufzeit, Strombegrenzung der LEDs und je Dienst Zustand,
  Startzeit und Neustarts. Hinweise (z. B. Unterspannung) erscheinen zusätzlich als Banner auf allen Seiten.
  **Quittieren** im Banner blendet die gerade angezeigten Hinweise bis zum nächsten Neustart aus (auf allen Geräten);
  ein neuer Hinweis – z. B. Unterspannung *jetzt* nach „seit dem Start“ – erscheint wieder. Unter Status steht weiter alles.
- **Protokolle ohne SSH:** Status → Reiter *Protokolle*: letzte Zeilen je Dienst aus dem Journal (das Backend liest es über
  die Gruppe `systemd-journal`, steht in seiner Unit) sowie `update.log` und `network.log`; „nur Fehler/Warnungen“
  filtert.
- **Unterspannung:** Meldet die Firmware Unterspannung (Netzteil zu schwach), senkt der LED-Dienst seine
  Strombegrenzung schrittweise (je Meldung auf 75 %, bis 30 %) und hebt sie nach 5 Minuten ohne Unterspannung
  wieder an (+10 % je Minute).
- **Waage neu starten:** Status → Steuerung → *Waage neu starten*. Die Waage nullt beim Start neu (vorher nichts auflegen);
  die Seite wartet, bis sie sich mit neuer Boot-ID zurückmeldet. Ist die Waage nicht erreichbar, hilft nur Strom aus/an.
- Die Symbole legt `pi/scripts/install_desktop_shortcuts.sh` an (läuft bei Installation und jedem Update).
- Nach einem Neustart des Pi startet die Waage-Oberfläche wieder automatisch.

## Ton am Pi-Bildschirm

Kurze Töne über die Lautsprecher des Bildschirms, im Kiosk-Browser erzeugt (`frontend/static/sounds.js`, keine
Dateien). Nur der Pi-Bildschirm spielt, nicht Handy oder Laptop. Einstellungen unter **Einstellungen → Ton**:
Ton an/aus, Lautstärke, Bereiche einzeln, **Testton am Pi** (auch von Handy/Laptop aus).

| Bereich | Töne |
|---|---|
| Spiele (Spielbildschirm) | Spieler kommt dazu, Spielstart, Countdown in den letzten 5 s, Auflösung, Buzzer, Startsignal, Bombe tickt immer schneller und explodiert, Glücksrad, Nacht (Werwolf), ab an die Waage, Siegerfanfare |
| Waage | neuer Lauf (anderer Ton bei Lauf mit Fehler) |
| System-Hinweise | Waage offline / wieder da, Fehler von LEDs oder OLED, Update fertig / fehlgeschlagen |

Die Spieltöne folgen dem Lichtzustand der LEDs (`games/lights.py`). Der Kiosk startet Chromium mit
`--autoplay-policy=no-user-gesture-required`, sonst bliebe er bis zur ersten Berührung stumm. Kommt beim Testton
nichts: am Pi den Audio-Ausgang auf HDMI stellen (Lautsprecher-Symbol auf dem Desktop oder
`sudo raspi-config` → System Options → Audio).

## Power-Save & Auto-Shutdown

„Inaktiv“ heißt: kein Lauf **und** keine Bedienung (Touch/Maus/Tastatur am Pi, Bedienung der Weboberfläche,
Umschalten der Betriebsart). Läufe stehen in `last_run_received_at`, Bedienung in `last_activity_at`.

- Nach X Minuten Inaktivität → Power-Save: Bildschirm schwarz (bzw. aus), LEDs Sternenhimmel, OLED aus (konfigurierbar, Standard: 1 Minute; 0 = Power-Save aus).
  Entschieden wird an einer Stelle (Bildschirm-Dienst, `common/power.py`); LEDs und OLED folgen ihm, damit alles
  gleichzeitig dunkel und wieder hell wird. Ein Lauf oder eine Bedienung weckt LEDs und OLED sofort. Läuft der
  Bildschirm-Dienst nicht, rechnen LEDs und OLED wie früher selbst.
  Innerhalb von X Minuten nach einer selbst erkannten Berührung bleibt der Bildschirm immer an (auch wenn die
  Datenbank anderes meldet). Zusätzlich meldet der Kiosk Berührungen selbst an den Pi (höchstens alle 20 s) – so
  bleibt der Bildschirm in der Bedienung an, auch wenn der Dienst das Touch-Gerät nicht findet. Jeder Wechsel steht
  mit Grund im Journal: `journalctl -u wage-pi-screen-save | grep Bildschirm`. Ohne SSH: **Einstellungen → Bildschirm & Energie →
  Eingabegeräte prüfen** zeigt, welche Geräte der Kernel meldet, welche der Dienst beobachtet und die
  Bildschirm-Zeilen der Boot-Konfiguration.
- Nach Y Minuten Inaktivität (insgesamt, nicht zusätzlich zu X; Standard **10**, 0 = aus) → Pi fährt herunter (OLED zeigt Meldung). Einstellbar unter **Einstellungen → Bildschirm & Energie**
- In den ersten Minuten nach dem Start greifen weder Power-Save noch Auto-Shutdown (Schonfrist)
- Ein Touch auf den Bildschirm (oder Maus/Tastatur) startet die Zeit neu und weckt ihn sofort (ein HDMI-Monitor braucht danach meist 1–3 s, bis er das Signal wieder anzeigt). Unter Einstellungen → Bildschirm & Energie steht, welche Geräte erkannt wurden, wann zuletzt bedient wurde und ob der Touch verschwindet, während der Bildschirm aus ist (manche Monitore schalten ihn im Standby mit ab).
- HDMI-Bildschirm im Energiesparmodus (Einstellungen → Bildschirm & Energie): **Schwarzbild** (Vorgabe) legt im Kiosk eine schwarze Fläche über die Seite, der Monitor bleibt an und sein Touch aktiv – eine Berührung nimmt sie sofort weg, ohne auf der Seite etwas auszulösen. **Monitor ausschalten** schaltet das HDMI-Signal ab (spart mehr Strom); Monitore, die dabei ihren Touch mit abschalten, lassen sich dann nicht per Touch wecken. Beim Auto-Shutdown geht der Monitor immer ganz aus.
- Beim Schwarzbild dreht der Pi zusätzlich die Helligkeit des Monitors per DDC/CI auf 0 (abschaltbar, braucht einmalig `sudo apt install ddcutil` und einen Monitor mit DDC/CI). Der alte Wert kommt beim Aufwachen zurück – auch nach einem Neustart, beim Beenden des Dienstes und vor dem Auto-Shutdown, weil sich der Monitor die Helligkeit selbst merkt. Ob es klappt, steht unter Einstellungen → Bildschirm & Energie („Helligkeit per DDC/CI“).
- **Debug-Modus** (Schalter unter **Status → Steuerung**): Bildschirm, LEDs und OLED bleiben an, kein Auto-Shutdown – zum Arbeiten am Pi.
- **Spiele-Modus**: Bildschirm bleibt an; verbundene Spieler zählen als Bedienung, der Auto-Shutdown greift erst, wenn so lange niemand spielt.
- Unter **Status → Steuerung** gibt es außerdem Buttons für **Neu starten** und **Herunterfahren**
- Nach dem Neustart setzt `hw_power_mgmt.sh` alle Flags zurück

## Zuordnung der Person

Läufe tragen `age_ms` (so lange lag die Messung beim Absenden zurück; die Waage puffert Läufe, wenn der Pi offline ist). Der Pi speichert den Messzeitpunkt (`measured_at`) und ordnet den Lauf der Person zu, die **zu diesem Zeitpunkt** aktiv war (Tabelle `person_activations`), nicht der beim Eintreffen aktiven. Läufe ohne `age_ms` bekommen die aktuell aktive Person – außer sie stammen aus einem früheren Start der Waage
(nach einem Neustart aus ihrem Speicher nachgereicht, Boot-ID anders als im letzten Heartbeat): dann ist die Messzeit
unbekannt, sie bekommen die Person **Unbekannt** und die Notiz „Messzeit unbekannt … – Person bitte prüfen“
(zuordnen unter **Läufe**). In den Waagen-Spielen zählt nur ein Lauf, der nach Beginn des Spielzugs gemessen wurde.

## Zeitzone

Zeiten werden in UTC gespeichert. Statistik („Heute“, Tagesverlauf) und Oberfläche verwenden die lokale Zeit; die Zeitzone der Statistik ist `Europe/Berlin` und lässt sich mit der Umgebungsvariable `WAGE_PI_TIMEZONE` ändern.

## Datenbank

SQLite: `pi/data/wage_pi.sqlite3`

Tabellen:
- `runs` — alle Messläufe
- `devices` — bekannte ESP32-Geräte
- `persons` — Personen
- `app_state` — Konfiguration und Status (Key/Value)
- `person_activations` — wann welche Person aktiv gesetzt wurde

Sicherungen (**Status → Sicherung**):
- automatisch einmal am Tag (kurz nach dem Start des Pi, danach alle 6 h geprüft) auf die SD-Karte
  (`pi/data/backups/`, max. 10) und – falls ein USB-Stick steckt – zusätzlich dorthin (Ordner `wage-backups`, max. 30),
  Schlägt die automatische Sicherung fehl, versucht der Pi es nach etwa einer Stunde erneut (nicht erst am nächsten Tag),
- vor jedem Update und vor jedem Wiederherstellen,
- von Hand: **Herunterladen** (Handy/Laptop), **Auf USB-Stick sichern**, **Jetzt auf SD-Karte sichern**,
- WLAN-Passwörter sind in keiner dieser Sicherungen. **mit Passwörtern (für neue SD-Karte)** lädt eine Datei, in der
  sie zusätzlich stehen (nur in dieser heruntergeladenen Datei, `app_state backup_secrets`); beim Wiederherstellen
  kommen sie zurück nach `secrets.json`. Eine Sicherung ohne Passwörter behält beim Wiederherstellen die
  bisherigen dieses Pi; auf einer neuen SD-Karte müssen sie dann neu eingegeben werden,
- **Wiederherstellen** aus einer heruntergeladenen Datei ersetzt alle Läufe, Personen und Einstellungen
  (die Datei wird vorher geprüft, der jetzige Stand gesichert).

Kopiert wird immer über die SQLite-Backup-Schnittstelle (im WAL-Modus fehlten in einer einfachen Dateikopie evtl. die
neuesten Läufe). Als USB-Stick zählt ein unter `/media` oder `/mnt` eingehängtes `/dev/sd*`-Gerät.

## sudo-Rechte

`install.sh` (über `scripts/setup_sudoers.sh`) legt die Regeln für den Benutzer `wage` an:
```bash
/etc/sudoers.d/wage-update    → sudo systemctl, sudo install   (Update, Dienste)
/etc/sudoers.d/wage-shutdown  → sudo shutdown, sudo reboot
/etc/sudoers.d/wage-network   → sudo nmcli (WLAN-Scan)
```
Netzwerk- und LED-Dienst laufen ohnehin als root. Das Update braucht keine weiteren Rechte; Schritte, für die
eine Regel fehlt, werden übersprungen und im `update.log` vermerkt.

## Fehlerbehebung

| Problem | Lösung |
|---|---|
| Backend startet nicht | `journalctl -u wage-pi-backend -f` |
| LEDs gehen nicht an | `sqlite3 ~/wage/pi/data/wage_pi.sqlite3 "UPDATE app_state SET value='0' WHERE key='led_shutdown';"` dann `sudo systemctl restart wage-pi-leds` |
| OLED nicht erkannt | `i2cdetect -y 1` — Adresse 0x3C prüfen |
| Kiosk zeigt alte Version | `sudo systemctl restart wage-pi-kiosk` (das Browser-Profil liegt im Arbeitsspeicher und wird dabei geleert) |
| Netzwerk anwenden schlägt fehl | `journalctl -u wage-pi-network -n 50` bzw. `cat ~/wage/pi/logs/network.log`, dazu `sudo journalctl -u NetworkManager -f` |
| Update schlägt fehl | Status → Protokolle → „Update“, oder `cat ~/wage/pi/logs/update.log` |
| Dienst läuft nicht / startet oft neu | Status → Gesundheit des Pi (Zustand, Neustarts) und Status → Protokolle für den Dienst |
| Banner „Unterspannung“ | Netzteil mit mehr Leistung bzw. kürzeres/dickeres Kabel; bis dahin senkt der LED-Dienst den Strom selbst |
| Kästchen statt Symbolen am Pi-Bildschirm | `sudo apt install fonts-noto-color-emoji fonts-symbola`, dann `sudo systemctl restart wage-pi-kiosk` |
| Kein Ton | Testton unter Einstellungen → Ton; Audio-Ausgang auf HDMI stellen (`sudo raspi-config` → System Options → Audio) |
| Bildschirm wird schwarz / lässt sich nicht wecken | `journalctl -u wage-pi-screen-save --since today \| grep -E "Bildschirm\|DDC"`; Einstellungen → Bildschirm & Energie zeigt erkannte Touch-Geräte und den DDC-Stand |
| „Im Spiele-WLAN gibt es nur die Spiele“ beim Öffnen der Weboberfläche | Gewollt: aus dem Spiele-WLAN ist sie gesperrt. Zum Einstellen das Gerät ins Haus-WLAN/LAN bringen oder den Pi-Bildschirm nutzen |
| Handy öffnet das Spiel nicht (`ERR_LOCAL_NETWORK_PERMISSION_MISSING`) | Spiele-WLAN neu verbinden, das Anmeldefenster „Im WLAN anmelden“ nutzen; sonst in Android bei Chrome „Geräte in der Nähe“ erlauben. Prüfen: `journalctl -u wage-pi-games \| grep Anmeldefenster` |

## Tests und Entwicklung

```bash
cd pi
pip install -r requirements-dev.txt
python -m pytest -q tests
ruff check .                         # Code-Prüfung (Regeln in ruff.toml)
python scripts/check_frontend.py     # Weboberfläche: Skript-Syntax, Knopf-Handler je Seite
```

Backend lokal starten (ohne Dienste, mit Neuladen von Hand): `bash scripts/start_dev.sh` (nutzt `pi/.venv`).

Die Tests laufen mit eigenem Datenordner (`WAGE_PI_DATA_DIR`, Zustandsdateien in `WAGE_PI_RUNTIME_DIR`) und berühren die echte Datenbank nicht; die GitHub-CI führt Tests, `ruff` und die Prüfung der Weboberfläche bei Änderungen unter `pi/` aus. `scripts/test_api.sh` prüft dagegen einen laufenden Pi und räumt seine Testdaten am Ende wieder weg.
