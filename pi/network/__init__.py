"""Netzwerk der Waage: AP fuer die Waage auf dem eingebauten WLAN, WLAN-Liste fuer den USB-Stick.

settings  - Datenmodell, Pruefung und Speicherung (gemeinsam fuer Backend und Netzwerkdienst)
adapters  - Erkennung eingebautes WLAN / USB-Stick, feste MAC-Adressen
profiles  - NetworkManager-Profile (Keyfiles) als Soll-Inhalt
nm        - Aufrufe von nmcli und iw
reconcile - Abgleich Soll/Ist
service   - Netzwerkdienst (systemd: wage-pi-network)
"""
