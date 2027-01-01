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

## Stückliste

Gekaufte Teile (Bezug: Amazon). Pins und Verkabelung stehen in den Hardware-Abschnitten von
[`wage-esp32/README.md`](wage-esp32/README.md#hardware) und [`pi/README.md`](pi/README.md#hardware).

**Waage**

| Teil | Typ / Produkt | Menge |
|---|---|---|
| Mikrocontroller | ESP32-Entwicklungsboard, ESP-WROOM-32, CP2102, 38 Pins, USB-C (DUBEUYEW) – in PlatformIO `esp32dev` | 1 |
| Wägezellen | 1-kg-Wägezelle mit HX711-Modul (Geekstory, Set) | 2 |
| OLED | 1,3″, 128×64, I2C, SH1106 (AZDelivery) | 1 |
| LED-Ring 1 (160 LEDs) | WS2812B-COB-Streifen, 5 V, 5 mm breit (TOPAI) | 160 LEDs |
| LED-Ring 2 (24 LEDs) | WS2812B-Ring, 24 LEDs, 5 V (TOPXCDZ) | 1 |
| Pegelwandler | SN74AHCT125N, DIP-14 (je Ring ein Gatter) | 1 |
| Pufferkondensatoren | Elko 1000 µF, 16 V (parallel an der 5-V-Versorgung) | 4 |

**Raspberry Pi**

| Teil | Typ / Produkt | Menge |
|---|---|---|
| Rechner | Raspberry Pi 4 Model B, 8 GB | 1 |
| Bildschirm | ROADOM 7″ Touch, 1024×600 IPS, HDMI, Lautsprecher eingebaut | 1 |
| WLAN-Stick | TP-Link Archer T2U Nano (AC600) – Haus- bzw. Spiele-WLAN | 1 |
| OLED | 0,96″, 128×64, I2C, SSD1315, gelb/blau (GERUI, 4er-Pack) – in den Einstellungen Typ „SSD1306“ wählen | 1 |
| LED-Rahmen (4 Ringe, 324 LEDs) | WS2812B-COB-Streifen, 5 V, 5 mm breit (TOPAI) | 324 LEDs |

**An beiden Geräten**

| Teil | Typ / Produkt | Menge je Gerät |
|---|---|---|
| USB-A-Einbaubuchse | 2-Draht, 3 A, Schnappbefestigung (RUNCCI-YUN) | 1 |
| USB-C-Einbaubuchse | 2-polig, 3 A, Schnappbefestigung (KUOQIY) | 2 |
| Kippschalter | rund, KCD1, 2 Pin, ein/aus (Hanibos) | offen |
| Stromkabel | USB-C-Stecker 90° auf offenes Ende, 22 AWG, 5 V 3 A (RUNCCI-YUN) | offen |
| Stromversorgung | Powerbank Hinne, 10 000 mAh, eingebaute Ladekabel, Anzeige, 15 × 6,9 × 1,8 cm (Waage bisher mit 22 W angegeben) | 1 |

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

- Stückliste: [oben](#stückliste)
- Waage / ESP32: [`wage-esp32/README.md`](wage-esp32/README.md) – Hardware, Konfiguration, Schnittstelle, LED-Muster, Diagnose
- Raspberry Pi: [`pi/README.md`](pi/README.md) – Dienste, Netzwerk, Spiele, LED-Rahmen, Ton, Energiesparen, Gesundheit, Sicherung, API, Fehlerbehebung
