# Schnittstellen

## Waage → Pi

Die Waage schickt jeden Lauf per `HTTP POST /api/v1/runs` an den Pi:

```json
{
  "protocol_version": 1,
  "device_id": "waage-01",
  "boot_id": 4711,
  "run_number": 1,
  "event_id": "waage-01-4711-1",
  "time_ms": 12345,
  "start_weight_g": 335.5,
  "min_weight_g": 12.3,
  "start_drop_threshold_g": 16.8,
  "stop_rise_threshold_g": 16.8,
  "status": "ok",
  "firmware_version": "beta-abc1234",
  "queue_depth": 0,
  "age_ms": 0
}
```

- Die Boot-ID ist ein dauerhafter Zähler (Startwert beim ersten Start zufällig); die Event-ID
  `<device>-<boot>-<lauf>` ist damit auch nach Neustarts eindeutig.
- `age_ms` sagt dem Pi, wie lange die Messung zurückliegt: Er ordnet den Lauf der Person zu, die **zur Messzeit**
  aktiv war (siehe [Bedienung](pi-bedienung.md#läufe-und-personen)).

**Heartbeat:** alle 30 s an `…/api/v1/runs/heartbeat` (Gerät, Boot-ID, Firmware, Queue, WLAN-Umzug-Stand); der Pi
zeigt die Waage nach 90 s ohne Heartbeat als offline. Ist der Pi offline, fragt die Waage nur alle 60 s nach. Der
Heartbeat wartet nie auf das Netzwerk (`src/nb_http.cpp`: Socket im Non-Blocking-Modus, die Hauptschleife fragt bei
jedem Durchlauf kurz nach). Er läuft deshalb auch bei bereitstehendem Glas, ohne den Messstart zu verzögern; nur
während einer Messung startet keiner. Steht als Ziel ein Rechnername statt einer IP, bleibt der bisherige Weg
(HTTPClient, nur im Leerlauf), weil die Namensauflösung blockieren würde.

**Puffer und Wiederholen:** Läufe werden gepuffert, wenn der Pi offline ist (höchstens 50):
- Alle 50 Läufe überleben einen Neustart und ein OTA-Update (Flash). Die neuesten 20 stehen im bisherigen Format im
  NVS-Eintrag `runq/q` (liest auch eine ältere Firmware), die älteren bis zu 30 kompakt in `runq/q2`. Ist der NVS
  knapp, wird `q2` ausgelassen (Einstellungen haben Vorrang), dann sind es die neuesten 20. Nach einem Neustart fehlt
  den Läufen das Alter (`age_ms`).
- Antwortet der Pi mit einem Datenfehler (HTTP 400, 413, 415, 422), wird der Lauf verworfen statt die Queue zu
  blockieren. Andere 4xx (404 falscher Pfad, 401/403, 405 …) kommen von falschen Einstellungen: Der Lauf bleibt
  erhalten, die Waage zeigt „Sendefehler“ und versucht es alle 30 s erneut (nach einer Änderung des Ziels sofort).
  5xx und Verbindungsfehler werden alle 5 s wiederholt.

## Pi – REST-API (Port 8000)

Swagger UI: `http://<Pi-IP>:8000/docs`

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
| GET | `/api/v1/status/stream` | SSE-Live-Stream (alle Seiten; gesendet wird bei Änderung, verglichen alle 2 s) |
| GET/POST | `/api/v1/config/network` | Netzwerk-Einstellungen |
| GET | `/api/v1/config/network/scan` | WLAN-Scan |
| POST | `/api/v1/config/network/apply` | Netzwerk anwenden; `GET …/status`, `GET …/action` = Stand |
| POST | `/api/v1/config/network/wifi` | WLAN für den USB-Stick speichern; `PUT`/`DELETE …/wifi/{id}`, `POST …/wifi/{id}/connect`, `POST …/wifi/disconnect`, `POST …/wifi/test` |
| GET | `/api/v1/config/network/secret/ap-password` | gespeichertes Passwort anzeigen; ebenso `…/secret/client-password`, `…/secret/wifi/{id}` |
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
| POST | `/api/v1/system/restart-services` | wage-Dienste neu starten; `POST …/restart-all` = alle inkl. Kiosk |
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
| GET | `/api/v1/esp-firmware/cache` | Welche Waagen-Firmware liegt im Zwischenspeicher des Pi? |
| POST | `/api/v1/esp-firmware/sync` | Waagen-Firmware von GitHub laden (SHA256 gegen das Manifest geprüft) |
| GET | `/api/v1/esp-firmware/latest.bin` | Firmware für das OTA-Update der Waage |
| GET | `/api/v1/esp-firmware/last-install` | Welche Version zuletzt vollständig an die Waage ging |

Dazu die Seiten der Weboberfläche (`/`, `/runs`, `/stats`, `/persons`, `/games`, `/status`, `/config`,
`/config/leds`, `/ota`) und `/esp-proxy/…`: reicht das Webinterface der Waage durch (Seite **Waage**).

## Pi – Spieldienst (Port 8001)

Läuft nur im Spiele-Modus (`pi/games/service.py`).

| Methode | Pfad | Beschreibung |
|---|---|---|
| GET | `/` | Handy-Seite (Beitreten und Mitspielen) |
| GET | `/host` | Spielbildschirm (nur vom Pi-Bildschirm aus) |
| GET | `/api/info` | Betriebsart, ob ein Raum offen ist, Spielerzahl (und ob das Gerät aus dem Waage-WLAN kommt – dort gesperrt) |
| POST | `/api/join` | einem Raum beitreten (Raumcode, Name) |
| GET | `/api/whoami` | Handy am Pi schon bekannt? (Name und Code vorausfüllen, siehe [Spiele](spiele.md#wiederverbinden)) |
| GET | `/api/rules` | Anleitungen aller Spiele |
| GET | `/api/health` | Health-Check |
| GET | `/qr.svg?text=…` | QR-Code für einen Text |
| WebSocket | `/ws/play`, `/ws/host` | Verbindung von Handy bzw. Spielbildschirm |

Im Spiele-WLAN beantwortet zusätzlich Port 80 die Prüf-Adressen der Handys und leitet zum Spiel weiter
(`games/portal.py`).

## Webinterface der Waage

Unter der IP der Waage (`http://192.168.50.100`):

| Pfad | Beschreibung |
|---|---|
| `/` | Konfiguration und Debug (Seite des Webinterfaces); `POST /save` speichert (nur im Leerlauf oder Standby) |
| `POST /api/restart` | Neustart (vom Pi; nie mitten in einer Messung) |
| `/api/wifi/switch…` | WLAN-Umzug: `POST /api/wifi/switch`, `…/commit`, `…/cancel`, `GET /api/wifi/switch` (siehe [Netzwerk](netzwerk.md#umzug-in-ein-geändertes-waage-wlan)) |
| `POST /reset-error` (auch `/reset`) | Fehlerreset / neu nullen |
| `/debug/off` | alle Debug-Modi aus |
| `/ota`, `/ota/check`, `/ota/apply`, `/ota/status` | Firmware-Update vom Pi und Stand (siehe [Firmware](firmware.md#sicherheitsnetz-für-firmware-updates)) |
| `POST /ota/rollback` | zur anderen Firmware im Speicher wechseln |
