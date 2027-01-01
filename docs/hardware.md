# Hardware

Stückliste und Anschlüsse von Waage und Raspberry Pi.

## Stückliste

Gekaufte Teile (Bezug: Amazon).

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
| USB-A-Einbaubuchse | 2-Draht, 3 A, Schnappbefestigung (RUNCCI-YUN) | 1 |

**An beiden Geräten**

| Teil | Typ / Produkt | Menge je Gerät |
|---|---|---|
| USB-C-Einbaubuchse | 2-polig, 3 A, Schnappbefestigung (KUOQIY) | 2 |
| Kippschalter | rund, KCD1, 2 Pin, ein/aus (Hanibos) | 1 |
| Stromkabel | USB-C-Stecker 90° auf offenes Ende, 25 cm, 22 AWG, 5 V 3 A (RUNCCI-YUN) | 1 |
| Stromversorgung | Powerbank Hinne, 10 000 mAh, eingebaute Ladekabel, Anzeige, 15 × 6,9 × 1,8 cm (Waage bisher mit 22 W angegeben) | 1 |

## Waage (ESP32)

| Komponente | Pin | Wert |
|---|---|---|
| HX711 #1 DOUT | GPIO 32 | — |
| HX711 #1 SCK | GPIO 33 | — |
| HX711 #2 DOUT | GPIO 25 | — |
| HX711 #2 SCK | GPIO 26 | — |
| LED-Ring 1 | GPIO 5 | 160 Pixel, WS2812B |
| LED-Ring 2 | GPIO 14 | 24 Pixel, WS2812B |
| OLED SDA | GPIO 21 | I2C, 0x3C |
| OLED SCL | GPIO 22 | I2C, 0x3C |

Pins und Pixelzahlen stehen in `wage-esp32/include/config.h`.

### LEDs und Stromversorgung

- Datenleitungen über Pegelwandler **SN74AHCT125N** (je Ring ein Gatter): 3,3 V → 5 V, `OE` auf GND.
- 5-V-Versorgung am gemeinsamen Verzweigungspunkt mit Pufferkondensatoren (4 × 1000 µF parallel, Polarität beachten).
- Gemeinsame Versorgung für ESP32, Ring 1 und Ring 2; LED-Helligkeit wegen der Powerbank (22 W) begrenzt.
- **Erfahrung:** Bleiben immer dieselben Pixel ab einer festen Stelle dunkel (unabhängig von Muster, Firmware und
  Versorgung), die Verbindungsstellen des Streifens prüfen bzw. nachlöten. Ursache bei Ring 1 waren schwache Lötstellen.
  Zum Eingrenzen gibt es die Ring-1-Pixeldiagnose im Webinterface der Waage (siehe [Firmware](firmware.md#diagnose)).

## Raspberry Pi

| Komponente | Anschluss |
|---|---|
| WS2812B-LED-Rahmen | GPIO 18, eine Kette über 4 Ringe (Ring 2 und 3 in je 3 Abschnitte geteilt); Pixelbereiche je Abschnitt unter **Einstellungen → LEDs**, Vorgabe 80+80+82+82 = 324 Pixel (siehe [LEDs](leds.md)) |
| OLED | I2C-Bus 1, Adresse 0x3C (SSD1306 oder SH1106 – Typ unter **Einstellungen → Bildschirm & Energie** wählen) |
| Touchscreen | HDMI (oder DSI, Abschalten dann über `/sys/class/backlight/*`): im Energiesparmodus Schwarzbild (Vorgabe, Monitor und Touch bleiben an) oder Monitor aus per `wlopm`/`wlr-randr` unter Wayland (Ausgang optional über `WAGE_PI_DISPLAY_OUTPUT`, z. B. `HDMI-A-1`) |
| Touch-Eingabe | evdev, alle Touch-, Maus- und Tastaturgeräte gleichzeitig (USB-Touch des HDMI-Monitors oder DSI-ft5x06); Dienst läuft mit Gruppe `input` |
| Monitor-Helligkeit | DDC/CI über HDMI (`ddcutil`, Dienst mit Gruppe `i2c`) – im Schwarzbild auf 0, beim Aufwachen zurück |
| Lautsprecher | im HDMI-Monitor (Audio-Ausgang auf HDMI stellen) |
| WLAN | eingebaut: AP `wage-net` für die Waage; USB-WLAN-Stick: Haus-WLAN bzw. im Spiele-Modus das Spiele-WLAN (siehe [Netzwerk](netzwerk.md)) |
| Schriften | `fonts-noto-color-emoji` (Emojis) und `fonts-symbola` (Symbole) – ohne sie zeigt der Kiosk-Browser Kästchen statt 🟢 ⚖ 🏆 usw.; nachinstallieren: `sudo apt install fonts-noto-color-emoji fonts-symbola`, dann `sudo systemctl restart wage-pi-kiosk` |

Der LED-Dienst läuft als `root` (Zugriff auf `/dev/mem` für rpi_ws281x). Die LEDs hängen an derselben
Versorgung wie der Pi; deshalb gibt es eine Strombegrenzung, die bei Unterspannung automatisch sinkt
(siehe [LEDs](leds.md#helligkeit-und-strombegrenzung)).
