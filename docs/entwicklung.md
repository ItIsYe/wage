# Entwicklung

## Arbeitsweise

- Entwicklungsbranch ist `beta` (Standard-Branch). Änderungen kommen über Pull Requests mit CI.
- Der Pi aktualisiert sich aus `beta` (Einstellungen → Update), die Waage über Releases, die die CI aus `beta` baut
  (siehe [Firmware](firmware.md#releases)).
- CI (`.github/workflows/`):
  - `pi-tests.yml`: bei Änderungen unter `pi/` – `ruff`, Prüfung der Weboberfläche, pytest.
  - `esp32-firmware.yml`: bei Änderungen unter `wage-esp32/` (außer `.md`) – Host-Tests, Build, Größen- und
    Sicherheitsnetz-Prüfung; auf `beta` zusätzlich Release.

## Repo

```
wage/
├── wage-esp32/          Firmware der Waage (PlatformIO, C++)
│   ├── src/, include/   Ablauf der Messung in main.cpp; Module: Waage (scale), Lauf (run), LEDs (led_ring1/2), OLED (display), Webinterface
│   │                    (web_config), Senden an den Pi (external_interface, nb_http), OTA (ota, fw_safety),
│   │                    WLAN-Umzug (wifi_switch); feste Werte in include/config.h
│   └── test/            Host-Tests ohne Hardware (Unity, Umgebung native)
├── pi/                  Raspberry Pi (Python/FastAPI, SQLite)
├── docs/                Dokumentation
└── .github/workflows/   CI
```

### `pi/`

```
pi/
├── backend/        FastAPI, API-Endpunkte, Datenbank, Gesundheit/Protokolle (api_health), Sicherung (api_backup),
│                   Sperre fürs Spiele-WLAN (games_guard), Update (api_update, update_state)
├── common/         gemeinsam für Backend und Dienste: app_state lesen/schreiben (state), Zustandsdateien im
│                   Arbeitsspeicher (ramfile), gemeinsamer Energiesparzustand (power), Gesundheitswerte (health),
│                   Zeitstempel/IP/Watchdog (runtime), Betriebsart (mode), Ton (sound), Live-Bild der LEDs (ledlive),
│                   WLAN-Passwörter (secretstore), Eingabegeräte (inputdev)
├── frontend/       Jinja2-Templates + CSS/JS: core.js (alle Seiten: API, Status-Stream, Kiosk) und je Seite
│                   page-*.js; led-config.js (LED-Seite mit 3D-Ansicht); sounds.js: Töne für den Pi-Bildschirm
├── games/          Spieldienst (Minispiele): Räume, Beitritt, Spielbildschirm, Handy-Seite, Anmeldefenster (portal),
│                   Katalog mit Anleitungen (catalog), Spiele mit der Waage (scale_*), Rechtschreibung (spelling),
│                   Lichtzustände (lights); data/ = Fragen und Wörter, static/ = Seiten für Bildschirm und Handy
├── network/        Netzwerkdienst (Waage-WLAN, WLAN des Sticks, Spiele-WLAN, DNS fürs Anmeldefenster)
├── leds/           LED-Dienst, Muster (effects), Spiel-Lichter (game_lights), Pixelpositionen (layout),
│                   Rahmen-Modelle (models/), Strombegrenzung (power_limit), Unterspannung (undervoltage)
├── oled/           OLED-Dienst, Anzeige im Spiele-Modus (games_screen)
├── screen/         Bildschirm-Dienst: Energiesparen + Auto-Shutdown (screen_save), Ein/Aus (display),
│                   Helligkeit per DDC/CI (ddc), Touch/Maus/Tastatur (inputwatch)
├── scripts/        Installation, Update, Kiosk, Start-Staffelung (boot_gate), sudo-Regeln, Cronjob, Hilfen
├── systemd/        Service-Dateien
├── tools/          Entwickler-Werkzeuge (STEP-Modell → LED-Daten), laufen nicht auf dem Pi
├── tests/          pytest
├── data/           SQLite (wage_pi.sqlite3), Sicherungen, Passwörter – nicht im Repo
└── logs/           Logs – nicht im Repo
```

## Tests

**Pi:**
```bash
cd pi
pip install -r requirements-dev.txt
python -m pytest -q tests
ruff check .                         # Code-Prüfung (Regeln in ruff.toml)
python scripts/check_frontend.py     # Weboberfläche: Skript-Syntax, Knopf-Handler je Seite
```

Die Tests laufen mit eigenem Datenordner (`WAGE_PI_DATA_DIR`, Zustandsdateien in `WAGE_PI_RUNTIME_DIR`) und
berühren die echte Datenbank nicht. `scripts/test_api.sh` prüft dagegen einen laufenden Pi und räumt seine
Testdaten am Ende wieder weg.

Backend lokal starten (ohne Dienste, mit Neuladen von Hand): `bash scripts/start_dev.sh` (nutzt `pi/.venv`).
Spieldienst lokal: `python -m games.service` im Ordner `pi` (Port über `WAGE_GAMES_PORT`, Anmeldefenster aus mit
`WAGE_GAMES_PORTAL_PORT=0`, Spielleitung vom Laptop aus mit `WAGE_GAMES_HOST_ANY=1`; der Pi muss im Spiele-Modus
sein).

**Firmware** (Host-Tests ohne Hardware: Senden an den Pi, Sicherheitsnetz, Non-Blocking-HTTP, Lauf-Modul, WLAN-Umzug):
```bash
cd wage-esp32
pio test -e native
pio run                              # Build für die Waage
```

## Neues Spiel

- Klasse auf Basis von `games/engine.py` (Helfer dort: `ranking`, `option`, `pick_fresh`, `sync_events` für den
  Stand nach dem Verbinden).
- Eintrag in `games/catalog.py` (Titel, Spielerzahl, Einstellungen, `FACTORIES`) samt Anleitung in `RULES`; der Test
  `test_rules_match_game_constants` prüft, dass die Punktzahlen in der Anleitung zu den Konstanten passen.
- Ansicht für Bildschirm und Handy in `games/static/host-*.js` und `play-*.js` (gemeinsame Helfer in `common.js`;
  `host.js`/`play.js` sind Lobby, Verbindung und Verteilung auf die Spiele). Bei Änderungen an CSS/JS die
  Versionsnummer `?v=` in `host.html`/`play.html` hochzählen, sonst zeigen Handys den alten Stand.
- Licht und Ton: Lichtzustand in `games/lights.py`, Muster in `leds/game_lights.py`.
