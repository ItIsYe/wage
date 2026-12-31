# wage

Messsystem für Trinkzeiten: eine **Waage mit ESP32** misst, ein **Raspberry Pi** empfängt die Läufe, speichert sie
und zeigt sie an – mit Touch-Bildschirm, LED-Rahmen, OLED und einem Spiele-Modus für Minispiele mit Handys.

## Projektstruktur

```
wage/
├── wage-esp32/          ESP32-Firmware der Waage (PlatformIO, C++)
├── pi/                  Raspberry Pi: Backend, Weboberfläche, Dienste (Python/FastAPI, SQLite)
└── .github/workflows/   CI: Tests (Pi, Firmware-Host-Tests), Firmware-Build und -Release
```

## Kurzübersicht

| Komponente | Aufgabe |
|---|---|
| Waage (ESP32) | Gewicht messen (2× HX711), Lauf erkennen, Zeit messen, per HTTP an den Pi senden (mit Puffer, falls der Pi offline ist); eigene LED-Ringe und OLED; Webinterface, OTA-Update vom Pi |
| Pi – Backend & Weboberfläche | Läufe, Personen, Bestenliste, Statistik, CSV-Export; Konfiguration von Netzwerk, LEDs, Bildschirm und Ton; Updates für Pi und Waage; Gesundheit des Pi, Protokolle und Datensicherung (USB-Stick, Herunterladen) ohne SSH |
| Pi – Netzwerk | eigenes WLAN `wage-net` für die Waage; USB-WLAN-Stick fürs Haus-WLAN oder im Spiele-Modus fürs Spiele-WLAN (mit Anmeldefenster für die Handys) |
| Pi – Bildschirm | Kiosk-Browser auf dem Touch-Monitor, kurze Töne über dessen Lautsprecher, Energiesparmodus (Schwarzbild, Dimmen per DDC/CI, Wecken per Touch), Auto-Shutdown |
| Pi – LED-Rahmen | WS2812B-Ringe nach 3D-Modell: Muster je Zustand (25 Bilder/s), Spiel-Lichter, Testlicht, Strombegrenzung (bei Unterspannung automatisch gesenkt) |
| Pi – Spiele | Minispiele (Quiz, Stadt-Land-Fluss, Montagsmaler, Werwolf, Kombi-Spiele mit der Waage …): Pi-Bildschirm ist Spielleiter, Handys sind Controller |

## Branch

Aktiver Entwicklungsbranch: `beta`. Änderungen kommen über Pull Requests mit CI.

## Schnellstart

**Waage (ESP32):**
```bash
cd wage-esp32
pio run -t upload          # per USB; danach Updates über die OTA-Seite im Pi-Webinterface
```

**Pi:**
```bash
cd pi
bash scripts/install.sh
```

Updates des Pi: **Konfiguration → 5) System-Update** im Webinterface. Firmware der Waage: Seite **OTA-Update**
(die CI baut sie bei jeder Änderung unter `wage-esp32/` auf `beta` und veröffentlicht sie als Release).

## Dokumentation

- Waage / ESP32: [`wage-esp32/README.md`](wage-esp32/README.md) – Hardware, Konfiguration, Schnittstelle, LED-Muster, Diagnose
- Raspberry Pi: [`pi/README.md`](pi/README.md) – Dienste, Netzwerk, Spiele, LED-Rahmen, Ton, Energiesparen, Gesundheit, Sicherung, API, Fehlerbehebung
