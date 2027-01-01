# wage

Messsystem für Trinkzeiten: eine **Waage mit ESP32** misst, ein **Raspberry Pi** empfängt die Läufe, speichert sie
und zeigt sie an – mit Touch-Bildschirm, LED-Rahmen, OLED und einem Spiele-Modus für Minispiele mit Handys.

| Teil | Aufgabe |
|---|---|
| Waage (ESP32) | Gewicht messen (2× HX711), Lauf erkennen, Zeit messen, per HTTP an den Pi senden (mit Puffer, falls der Pi offline ist); eigene LED-Ringe und OLED; Webinterface, Firmware-Update vom Pi mit Sicherheitsnetz |
| Pi – Backend & Weboberfläche | Läufe, Personen, Bestenliste, Statistik, CSV-Export; Einstellungen für Netzwerk, LEDs, Bildschirm und Ton; Updates für Pi und Waage; Gesundheit des Pi, Protokolle und Datensicherung ohne SSH |
| Pi – Netzwerk | eigenes WLAN `wage-net` für die Waage; USB-WLAN-Stick fürs Haus-WLAN oder im Spiele-Modus fürs Spiele-WLAN (mit Anmeldefenster für die Handys) |
| Pi – Bildschirm | Kiosk-Browser auf dem Touch-Monitor, kurze Töne über dessen Lautsprecher, Energiesparen (Schwarzbild, Dimmen per DDC/CI, Wecken per Touch), Auto-Shutdown |
| Pi – LED-Rahmen | WS2812B-Ringe nach 3D-Modell: Muster je Zustand (25 Bilder/s), Spiel-Lichter, Testlicht, Strombegrenzung |
| Pi – Spiele | 17 Minispiele (Quiz, Stadt-Land-Fluss, Montagsmaler, Werwolf, Kombi-Spiele mit der Waage …): der Pi-Bildschirm ist Spielleiter, die Handys sind Controller |

## Schnellstart

**Pi** (Raspberry Pi OS mit Desktop, Benutzer `wage`, Repo unter `/home/wage/wage`):
```bash
cd pi
bash scripts/install.sh
```
Weboberfläche: `http://<Pi-IP>:8000`. Updates danach über **Einstellungen → Update**.

**Waage:** einmal per USB flashen (`cd wage-esp32 && pio run -t upload`), danach neue Firmware über die Seite
**Firmware** der Pi-Oberfläche. Die CI baut sie bei jeder Änderung unter `wage-esp32/` auf `beta` und
veröffentlicht sie als Release.

## Dokumentation

| Thema | Inhalt |
|---|---|
| [Hardware](docs/hardware.md) | Stückliste, Anschlüsse von Waage und Pi, LEDs und Stromversorgung |
| [Pi: Aufbau, Installation, Update](docs/pi-einrichtung.md) | Dienste, Startreihenfolge, Installation, Update, sudo-Rechte |
| [Pi: Bedienung](docs/pi-bedienung.md) | Weboberfläche, Steuerung, Gesundheit, Ton, Energiesparen, Läufe und Personen, Sicherung |
| [Netzwerk](docs/netzwerk.md) | Waage-WLAN, USB-Stick, Passwörter, WLAN der Waage, Umzug bei geändertem `wage-net` |
| [Spiele](docs/spiele.md) | Spiele-Modus, Spiele-WLAN, alle Spiele mit Regeln und Punkten |
| [LED-Rahmen](docs/leds.md) | Zustände und Muster, Helligkeit und Strombegrenzung, 3D-Modell und Pixelzuordnung |
| [Firmware der Waage](docs/firmware.md) | Messung, LED-Muster, Webinterface, Update per OTA, Sicherheitsnetz, Diagnose, Releases |
| [Schnittstellen](docs/schnittstellen.md) | Waage → Pi, REST-API des Pi, Spieldienst, Webinterface der Waage |
| [Fehlerbehebung](docs/fehlerbehebung.md) | Häufige Probleme an Pi und Waage |
| [Entwicklung](docs/entwicklung.md) | Arbeitsweise, CI, Ordnerstruktur, Tests, neues Spiel |

## Repo

```
wage/
├── wage-esp32/          Firmware der Waage (PlatformIO, C++)
├── pi/                  Raspberry Pi: Backend, Weboberfläche, Dienste, Spiele (Python/FastAPI, SQLite)
├── docs/                Dokumentation
└── .github/workflows/   CI: Pi-Tests, Firmware-Tests, -Build und -Release
```

Entwicklungsbranch ist `beta`; Änderungen kommen über Pull Requests mit CI.
