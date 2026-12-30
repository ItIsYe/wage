# wage-esp32

ESP32 Firmware für die Waage — misst Trinkzeiten und sendet Läufe an den Raspberry Pi.

## Hardware

| Komponente | Pin | Wert |
|---|---|---|
| HX711 #1 DOUT | GPIO 32 | — |
| HX711 #1 SCK | GPIO 33 | — |
| HX711 #2 DOUT | GPIO 25 | — |
| HX711 #2 SCK | GPIO 26 | — |
| LED Ring 1 | GPIO 5 | 160 Pixel, WS2812B |
| LED Ring 2 | GPIO 14 | 24 Pixel, WS2812B |
| OLED SDA | GPIO 21 | I2C, 0x3C |
| OLED SCL | GPIO 22 | I2C, 0x3C |

## Tests

Host-Tests ohne Hardware (Lauf-Modul und Queue):
```bash
cd wage-esp32
pio test -e native
```

## Build & Flash

```bash
cd wage-esp32

# Lokal flashen
pio run -t upload

# OTA über WLAN (ESP muss laufen, PC im selben Netz)
pio run -e esp32dev-ota -t upload
```

## Konfiguration

Alle Einstellungen in `include/config.h`. Wichtigste Werte:

```cpp
PIXEL_COUNT = 160           // Ring 1 Pixel
RING2_PIXEL_COUNT = 24      // Ring 2 Pixel
HEARTBEAT_INTERVAL_MS = 30000   // Heartbeat alle 30s
OFFLINE_PROBE_INTERVAL_MS = 60000  // Pi-Probe alle 60s wenn offline
STANDBY_AFTER_MS = 25000    // Standby nach 25s ohne Glas
TIMING_MAX_MS = 240000      // Messung nach 240s ohne Stop abbrechen
```

**Zeitlimit:** Wird das Glas angehoben und nicht innerhalb von 240 s zurückgestellt, bricht die Waage die Messung ab (OLED „Abbruch / Zeitlimit“, Ring 1 blinkt rot). Der Lauf wird verworfen und nicht an den Pi gesendet; danach geht es über „Bitte leeren“ zurück in den Leerlauf.

## Webinterface

Erreichbar unter der IP der Waage (im `wage-net` `http://192.168.50.100`, im Fallback-AP unter der AP-IP; im Pi
eingebettet unter **Waage-Config**):
- Konfiguration: Kalibrierung, Schwellwerte, Netzwerk, Gerätename, externe Schnittstelle
- Debug: LED-Modi, Pixel-Test, Ring-1-Diagnose, Logs
- OTA: Firmware-Update vom Pi (`/ota`, `/ota/check`, `/ota/apply`, `/ota/status`)
- Schnittstellen für den Pi: `POST /api/restart` (Neustart), `/api/wifi/switch…` (WLAN-Umzug, siehe unten),
  `/reset-error` (Fehlerreset / neu nullen)

## Netzwerk

- **AP-Modus** (Standard): SSID `Waage-Config`, Passwort `waagecfg1`
- **STA-Modus**: verbindet sich mit `wage-net` (Pi-AP) oder Haus-WLAN
- Statische IP im `wage-net`: `192.168.50.100`
- API-Ziel: `http://192.168.50.1:8000/api/v1/runs` (Host `192.168.50.1`, Port `8000` = Vorgabe, Pfad `/api/v1/runs`)
- Geraete-Name aendern wirkt sofort fuer neue Laeufe und den Heartbeat (kein Neustart noetig)
- Externe Schnittstelle aus: bereits gepufferte Laeufe bleiben erhalten und werden nach dem Einschalten gesendet; neue Laeufe werden nicht gepuffert
- Fehlerreset / Neu nullen (Webinterface): greift immer und sofort, auch bei verrutschtem Nullpunkt (Fehler NEGATIVE). Vorher nichts auf die Waage legen - genullt wird, was gerade draufliegt
- Neustart vom Pi (`POST /api/restart`, Knopf "Waage neu starten" auf der Status-Seite des Pi): nie mitten in einer Messung (folgt direkt danach), gesperrt waehrend Firmware-Update und WLAN-Umzug. Noch nicht uebernommene Einstellungen werden vorher gespeichert, nicht gesendete Laeufe bleiben im Flash. Beim Start nullt die Waage neu

### Umzug in ein geändertes Waage-WLAN (vom Pi angestoßen)
Ändert sich Name oder Passwort von `wage-net`, zieht die Waage mit um (`src/wifi_switch.cpp`):
- `POST /api/wifi/switch` (`ssid`, `password`): neue Daten nur **vormerken** (nur im Leerlauf). Antwort enthält
  eine Prüfsumme (SHA-256 über `SSID\nPasswort`), das Passwort wird nicht zurückgeschickt. Die alten Daten bleiben aktiv.
- Stellt der Pi seinen AP um, verliert die Waage die Verbindung und versucht es mit den vorgemerkten Daten.
- `POST /api/wifi/switch/commit` (`checksum`): Freigabe durch den Pi, sobald sich die Waage über den neuen AP gemeldet
  hat. Erst jetzt werden die alten Daten überschrieben. Fehlt die Freigabe, übernimmt die Waage die Daten selbst,
  wenn sie 3 Minuten stabil verbunden ist und der Pi antwortet.
- Klappt es nicht innerhalb von 5 Minuten, fällt die Waage von selbst auf die alten Daten zurück (der Pi stellt
  seinen AP nach 3 Minuten zurück). Eine Vormerkung, die der Pi nicht nutzt, verfällt nach 10 Minuten.
- `POST /api/wifi/switch/cancel` verwirft, `GET /api/wifi/switch` zeigt den Zustand. Die Vormerkung liegt nur im
  RAM: nach einem Neustart gelten die alten Daten.
- Der Heartbeat meldet `wifi_switch` (Version der Funktion) und `wifi_switch_state` (0 = nichts, 1 = vorgemerkt,
  2 = versucht mit neuen Daten).

## LED-Patterns

| Pattern | Bedeutung |
|---|---|
| Rot (Boot) | Initialisierung |
| Blau Spinner | Tarierung |
| Grün/Blau alternierend | Warte auf Glas |
| Blau Spinner (schnell) | Messung läuft |
| Grün + Blau Flash | Lauf erfolgreich |
| Sternenhimmel (Twinkle) | Standby |
| Rot blinkend | Fehler |

## Externe Schnittstelle

Sendet Läufe per `HTTP POST /api/v1/runs` an den Pi:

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

Zusätzlich alle 30 s ein Heartbeat an `…/api/v1/runs/heartbeat` (Gerät, Boot-ID, Firmware, Queue, WLAN-Umzug-Stand);
der Pi zeigt die Waage nach 90 s ohne Heartbeat als offline. Ist der Pi offline, fragt die Waage nur alle 60 s nach.

Queue und Retry sind eingebaut — Läufe werden gepuffert wenn der Pi offline ist (max. 50):
- Die neuesten 20 Läufe überleben einen Neustart und ein OTA-Update (Flash). Nach einem Neustart fehlt ihnen das Alter (`age_ms`).
- Antwortet der Pi mit einem endgültigen Fehler (HTTP 4xx, z. B. 422), wird der Lauf verworfen statt die Queue zu blockieren. 5xx und Verbindungsfehler werden wiederholt.
- `age_ms` im Lauf sagt dem Pi, wie lange die Messung zurückliegt: Er ordnet den Lauf der Person zu, die **zur Messzeit** aktiv war.
- Die Boot-ID ist ein dauerhafter Zähler (Startwert beim ersten Start zufällig); die Event-ID `<device>-<boot>-<lauf>` ist damit auch nach Neustarts eindeutig.

## Diagnose

**Ring 2 Unabhängigkeitstest** — in `config.h` setzen:
```cpp
static constexpr bool RING2_FORCE_INDEPENDENT_TEST = true;
```
Erwartung: Ring 1 normal, Ring 2 zeigt Pixel 0=Rot, 1=Grün, 2=Blau, 3=Weiß.
Nach dem Test wieder auf `false` setzen.

**Debug-Log** — in `config.h`:
```cpp
static constexpr bool MASTER_DEBUG_LOG = true;
```
Gibt alle Zustände über Serial aus. Für Produktion auf `false`.

**Ring-1-Pixeldiagnose** — im Webinterface (Debug-Bereich) die Checkbox „Ring 1 Diagnose“ aktivieren:
Der Strip schaltet jeden physischen Pixel einzeln nacheinander ein (~400 ms, dezentes Weiß) und gibt den Index über Serial aus.
So lässt sich ablesen, ab welchem Pixel das Signal abbricht. Wird nicht gespeichert (nach Neustart wieder aus).

## Build-Umgebung

Plattform und Bibliotheken sind in `platformio.ini` fest gepinnt (`espressif32@7.1.3`, Arduino-Core 2.0.17).
Ohne Pin zieht PlatformIO die jeweils neueste Plattform — mit dem neueren Core passt die Firmware nicht mehr in die Standard-OTA-Partition (1 310 720 Bytes) und der Build bricht ab.
Ein Plattform-Update daher bewusst vornehmen und die Flash-Auslastung im Build-Log prüfen.

## FastLED

Gepinnt auf Version `3.7.0` — stabil für WS2812B auf ESP32 mit aktivem WiFi.
Neuere Versionen (3.10+) haben mit dem RMT-Treiber auf dieser Hardware Timing-Probleme gezeigt.
Build-Flag: `FASTLED_INTERRUPT_RETRY_COUNT=8` (Neuübertragung bei durch WiFi-Interrupts gestörten Frames).
`FASTLED_ALLOW_INTERRUPTS=0` nicht setzen — wird von FastLED auf ESP32 abgelehnt.

## LED-Code

- Ring 1 und Ring 2 rendern unabhängig voneinander, jeder mit eigenem Standby-Sternenhimmel (kein gemeinsamer „Shared Standby“ mehr).
- Das „Warte auf Glas“-Muster (abwechselnd gerade/ungerade Dreiergruppen) wird zur Laufzeit aus `PIXEL_GROUPS` berechnet — Änderungen an `PIXEL_COUNT` brauchen keine Anpassung von Arrays.
- Beim Boot: 300 ms Wartezeit und zwei `FastLED.show()`-Aufrufe, damit die Versorgung stabil ist.

## Hardware-Hinweise LEDs

- Datenleitungen über Pegelwandler **SN74AHCT125N** (je Ring ein Gatter): 3,3 V → 5 V, `OE` auf GND.
- 5-V-Versorgung am gemeinsamen Verzweigungspunkt mit Pufferkondensatoren (4 × 1000 µF parallel, Polarität beachten).
- Gemeinsame Versorgung für ESP32, Ring 1 und Ring 2; LED-Helligkeit wegen Powerbank (22 W) begrenzt.
- **Erfahrung:** Wenn immer dieselben Pixel ab einer festen Stelle dunkel bleiben (unabhängig von Muster, Firmware und Versorgung), die Verbindungsstellen des Strips prüfen bzw. nachlöten. Ursache bei Ring 1 waren schwache Lötstellen.

## GitHub Actions

Bei jedem Push auf `beta`, der `wage-esp32/**` ändert, laufen die Host-Tests und der Build; das Ergebnis wird als
Release `esp32-beta-<version>` veröffentlicht und `esp32-latest` darauf umgestellt (daraus holt sich der Pi die
Firmware, SHA256 über das Manifest geprüft). Das fertige `.bin` ist über die OTA-Seite im Pi-Webinterface installierbar.
Es bleiben die neuesten 20 `esp32-beta-*`-Releases, ältere werden samt Tag gelöscht.
Bei Pull Requests wird ebenfalls getestet und gebaut (Kompilier- und Größenprüfung), aber kein Release veröffentlicht.
