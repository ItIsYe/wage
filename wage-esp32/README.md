# wage-esp32

Firmware der Waage (ESP32, PlatformIO): misst Trinkzeiten und sendet die Läufe an den Raspberry Pi.

```bash
pio test -e native                  # Host-Tests ohne Hardware
pio run                             # Build
pio run -t upload                   # per USB flashen (Ersteinrichtung)
pio run -e esp32dev-ota -t upload   # ArduinoOTA über WLAN
```

Im Betrieb kommt neue Firmware über die Seite **Firmware** der Pi-Oberfläche; die CI baut sie bei jeder Änderung
auf `beta` und veröffentlicht sie als Release.

## Dokumentation

- [Firmware: Messung, LED-Muster, Webinterface, Update per OTA, Sicherheitsnetz, Diagnose, Build](../docs/firmware.md)
- [Anschlüsse und Stückliste](../docs/hardware.md#waage-esp32)
- [Netzwerk der Waage und WLAN-Umzug](../docs/netzwerk.md#waage)
- [Schnittstelle zum Pi und Webinterface-Endpunkte](../docs/schnittstellen.md)
