# Firmware der Waage (ESP32)

Die Firmware (`wage-esp32/`, PlatformIO, C++) misst mit zwei Wägezellen (HX711), erkennt Glas und Trinkvorgang,
misst die Zeit und schickt jeden Lauf per HTTP an den Pi. Dazu kommen zwei eigene LED-Ringe, ein OLED, ein
Webinterface und Updates vom Pi. Anschlüsse: [Hardware](hardware.md#waage-esp32).

## Messung

Ablauf: Nullung beim Start (nichts auflegen) → warten auf Glas → Glas erkannt → bereit zur Zeitmessung → Glas wird
angehoben, die Zeit läuft → Glas zurück, Ergebnis → „Bitte leeren“ → Nullpunkt prüfen → wieder warten auf Glas.
Nach 25 s ohne Glas geht die Waage in den Standby (Sternenhimmel).

**Zeitlimit:** Wird das Glas angehoben und nicht innerhalb von 240 s zurückgestellt, bricht die Waage die Messung ab
(OLED „Abbruch / Zeitlimit“, Ring 1 blinkt rot). Der Lauf wird verworfen und nicht an den Pi gesendet; danach geht
es über „Bitte leeren“ zurück in den Leerlauf.

Was mit einem Lauf passiert (Puffer, Wiederholen, Heartbeat): [Schnittstellen](schnittstellen.md#waage--pi).

## LED-Muster

| Muster (Ring 1) | Bedeutung |
|---|---|
| Rot (fest) | Start/Nullung, „Bitte leeren“, Nullpunkt prüfen |
| Grün/Blau abwechselnd | Warte auf Glas |
| Grün (fest) | Glas erkannt |
| Grün blinkend | Bereit für die Zeitmessung |
| Blauer Spinner | Messung läuft |
| Grün + Blau Blitz | Lauf fertig |
| Sternenhimmel | Standby |
| Rot blinkend | Fehler, Zeitlimit |

Ring 1 und Ring 2 rendern unabhängig voneinander, jeder mit eigenem Standby-Sternenhimmel. Das „Warte auf
Glas“-Muster (abwechselnd gerade/ungerade Dreiergruppen) wird zur Laufzeit aus `PIXEL_GROUPS` berechnet – Änderungen
an `PIXEL_COUNT` brauchen keine Anpassung von Arrays. Beim Start: 300 ms Wartezeit und zwei `FastLED.show()`-Aufrufe,
damit die Versorgung stabil ist.

## Konfiguration

Feste Werte in `include/config.h`, die wichtigsten:

```cpp
PIXEL_COUNT = 160                  // Ring 1
RING2_PIXEL_COUNT = 24             // Ring 2
HEARTBEAT_INTERVAL_MS = 30000      // Heartbeat alle 30 s
OFFLINE_PROBE_INTERVAL_MS = 60000  // Pi-Prüfung alle 60 s, wenn offline
STANDBY_AFTER_MS = 25000           // Standby nach 25 s ohne Glas
TIMING_MAX_MS = 240000             // Messung nach 240 s ohne Stop abbrechen
```

Alles Weitere (Kalibrierung, Schwellwerte, Netzwerk, Gerätename, Ziel am Pi) stellt man im Webinterface ein; es wird
im Flash (NVS) gespeichert.

## Webinterface

Erreichbar unter der IP der Waage (im `wage-net` `http://192.168.50.100`, im Fallback-AP unter der AP-IP; in der
Pi-Oberfläche eingebettet unter **Waage**):
- Konfiguration: Kalibrierung, Schwellwerte, Netzwerk, Gerätename, externe Schnittstelle
- Debug: LED-Modi, Pixel-Test, Ring-1-Diagnose, Logs
- OTA: Firmware-Update vom Pi, Wechsel zur anderen Firmware im Speicher
- Schnittstellen für den Pi: Neustart, WLAN-Umzug, Fehlerreset (siehe [Schnittstellen](schnittstellen.md#webinterface-der-waage))

Verhalten:
- Gerätename ändern wirkt sofort für neue Läufe und den Heartbeat (kein Neustart nötig).
- Externe Schnittstelle aus: bereits gepufferte Läufe bleiben erhalten und werden nach dem Einschalten gesendet; neue
  Läufe werden nicht gepuffert.
- Fehlerreset / neu nullen greift immer und sofort, auch bei verrutschtem Nullpunkt (Fehler NEGATIVE). Vorher nichts
  auf die Waage legen – genullt wird, was gerade draufliegt.
- Neustart vom Pi (Knopf „Waage neu starten“ auf der Status-Seite des Pi): nie mitten in einer Messung (folgt direkt
  danach), gesperrt während Firmware-Update und WLAN-Umzug. Noch nicht übernommene Einstellungen werden vorher
  gespeichert, nicht gesendete Läufe bleiben im Flash. Beim Start nullt die Waage neu.

Netzwerk der Waage (WLAN, Fallback-AP, Umzug bei geändertem `wage-net`): [Netzwerk](netzwerk.md#waage).

## Update per OTA

Normalweg für neue Firmware:
1. Jede Änderung der Firmware auf `beta` baut die CI und veröffentlicht sie als Release (siehe [unten](#releases)).
2. Der Pi lädt sie stündlich (Cronjob, `pi/scripts/firmware_sync_cron.sh`) oder auf Knopfdruck („Von GitHub laden“)
   in seinen Zwischenspeicher; die SHA256-Prüfsumme wird gegen das Manifest geprüft.
3. In der Pi-Oberfläche unter **Firmware**: „Auf Update prüfen“, dann „Update installieren“. Die Waage holt die
   Firmware vom Pi (`/api/v1/esp-firmware/latest.bin`) und startet neu. Sie installiert nie von selbst.

Per USB (nur für die Ersteinrichtung oder einen neuen Bootloader) bzw. direkt per WLAN vom Entwicklungsrechner:
```bash
cd wage-esp32
pio run -t upload                  # per USB
pio run -e esp32dev-ota -t upload  # ArduinoOTA über WLAN (Waage läuft, Rechner im selben Netz)
```

### Sicherheitsnetz für Firmware-Updates

`src/fw_safety.cpp`. Eine neue Firmware (OTA vom Pi oder per `espota`) startet **auf Probe**:
- Bestätigt wird sie, wenn sie mindestens 60 s läuft **und** der Pi per HTTP geantwortet hat (ohne Pi-Ziel: nach 2 min).
  Dann kann sie auch das nächste Update vom Pi holen.
- Startet die Waage vorher neu (Absturz, Boot-Schleife, Stromausfall), startet der Bootloader automatisch wieder die
  vorherige Firmware.
- Antwortet der Pi 10 min lang nicht, schaltet die Waage selbst zurück – nur im Leerlauf, nie während einer Messung
  (OLED „Alte Firmware / Neustart...“).
- Vor einem weiteren Update und vor einem gewollten Neustart (`/api/restart`) wird die laufende Firmware bestätigt,
  damit immer eine startfähige Version bleibt.
- `GET /ota/status` meldet `fw_state` (`probe`, `bestaetigt`, `ungeprueft`, `notstart`), `auto_rollback`
  (`ja`/`nein`/`unbekannt`), `probe_left_s`, `other_version`, `can_switch` sowie `queue_depth`, `queue_flash` und
  `nvs_free`. Die Pi-Seite **Firmware** zeigt das an.
- `POST /ota/rollback` (Knopf „Vorherige Firmware starten“ auf der Pi-Seite): nur im Leerlauf; die Waage prüft das Image
  im anderen Speicherbereich vollständig und startet es. Eine Firmware, die ihre Probezeit nicht bestanden hat, wird
  nicht angeboten.
- Der Pi merkt sich, welche Version zuletzt vollständig an die Waage ging (`GET /api/v1/esp-firmware/last-install`).
  Läuft die Waage danach dauerhaft mit einer anderen, zeigt die Firmware-Seite „Update wurde zurückgenommen“.

Voraussetzung für das automatische Zurück ist ein Bootloader mit Rollback (`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE`).
Den bringt das aktuelle PlatformIO-Setup mit; er kommt aber nur per USB auf die Waage. Ob er drauf ist, zeigt
`auto_rollback` nach dem ersten Update. Ohne ihn bleibt der Knopf. Der Arduino-Core hat die Probezeit eingebaut, aber
bestätigt jede neue Firmware sofort beim Start; die Firmware ersetzt dafür `verifyRollbackLater()` (die CI prüft,
dass das Symbol aus der Firmware gelinkt ist).

## Diagnose

**Ring-1-Pixeldiagnose** – im Webinterface (Debug-Bereich) die Checkbox „Ring 1 Diagnose“ aktivieren: Der Streifen
schaltet jedes Pixel einzeln nacheinander ein (~400 ms, dezentes Weiß) und gibt den Index über Serial aus. So lässt
sich ablesen, ab welchem Pixel das Signal abbricht. Wird nicht gespeichert (nach Neustart wieder aus).

**Ring-2-Unabhängigkeitstest** – in `config.h` setzen:
```cpp
static constexpr bool RING2_FORCE_INDEPENDENT_TEST = true;
```
Erwartung: Ring 1 normal, Ring 2 zeigt Pixel 0 = Rot, 1 = Grün, 2 = Blau, 3 = Weiß. Danach wieder auf `false` setzen.

**Debug-Log** – in `config.h`:
```cpp
static constexpr bool MASTER_DEBUG_LOG = true;
```
Gibt alle Zustände über Serial aus. Für den Betrieb auf `false`.

## Build-Umgebung

- Plattform und Bibliotheken sind in `platformio.ini` fest gepinnt (`espressif32@7.1.3`, Arduino-Core 2.0.17). Ohne
  Pin zieht PlatformIO die jeweils neueste Plattform – mit dem neueren Core passt die Firmware nicht mehr in die
  Standard-OTA-Partition (1 310 720 Bytes) und der Build bricht ab. Ein Plattform-Update daher bewusst vornehmen und
  die Flash-Auslastung im Build-Log prüfen.
- **FastLED** ist auf `3.7.0` gepinnt – stabil für WS2812B auf dem ESP32 mit aktivem WLAN. Neuere Versionen (3.10+)
  hatten mit dem RMT-Treiber auf dieser Hardware Timing-Probleme. Build-Flag `FASTLED_INTERRUPT_RETRY_COUNT=8`
  (Neuübertragung bei durch WLAN-Interrupts gestörten Bildern). `FASTLED_ALLOW_INTERRUPTS=0` nicht setzen – wird von
  FastLED auf dem ESP32 abgelehnt.
- Umgebungen: `esp32dev` (Standard), `esp32dev-ota` (ArduinoOTA), `native` (Host-Tests ohne Hardware).

## Releases

Bei jedem Push auf `beta`, der Code unter `wage-esp32/` ändert (reine `.md`-Änderungen nicht), laufen die
Host-Tests und der Build; das Ergebnis wird als Release `esp32-beta-<commit>` veröffentlicht und `esp32-latest`
darauf umgestellt (daraus holt sich der Pi die Firmware). Es bleiben die neuesten 20 `esp32-beta-*`-Releases,
ältere werden samt Tag gelöscht. Bei Pull Requests wird ebenfalls getestet und gebaut (Kompilier- und
Größenprüfung), aber nichts veröffentlicht. Die Größenprüfung bricht ab 97 % der OTA-Partition ab (Warnung ab
92 %) und stellt sicher, dass das Sicherheitsnetz (`verifyRollbackLater`) in der Firmware steckt.
