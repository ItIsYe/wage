# wage-pi

Raspberry Pi der Waage: empfängt die Läufe der Waage, speichert sie in SQLite und stellt Weboberfläche,
Pi-Bildschirm (Kiosk mit Ton), LED-Rahmen, OLED und den Spiele-Modus (Minispiele mit Handys) bereit.

```bash
bash scripts/install.sh                 # Installation (einmalig)
bash scripts/update.sh                  # Update von Hand (sonst: Einstellungen → Update)
python -m pytest -q tests               # Tests (vorher: pip install -r requirements-dev.txt)
ruff check . && python scripts/check_frontend.py
```

Weboberfläche: `http://<Pi-IP>:8000`, API-Doku: `http://<Pi-IP>:8000/docs`, Spiele: Port 8001 (nur im Spiele-Modus).

## Dokumentation

- [Aufbau, Dienste, Installation, Update](../docs/pi-einrichtung.md)
- [Bedienung: Weboberfläche, Steuerung, Energiesparen, Sicherung](../docs/pi-bedienung.md)
- [Netzwerk](../docs/netzwerk.md)
- [Spiele](../docs/spiele.md)
- [LED-Rahmen](../docs/leds.md)
- [Schnittstellen (REST-API, Spieldienst)](../docs/schnittstellen.md)
- [Hardware und Anschlüsse](../docs/hardware.md#raspberry-pi)
- [Fehlerbehebung](../docs/fehlerbehebung.md)
- [Entwicklung: Ordnerstruktur, Tests, neues Spiel](../docs/entwicklung.md)
