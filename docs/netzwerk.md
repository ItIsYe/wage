# Netzwerk

Der Pi macht ein eigenes WLAN `wage-net` für die Waage auf. Der USB-WLAN-Stick verbindet den Pi mit dem Haus-WLAN
oder macht im Spiele-Modus das Spiele-WLAN für die Handys auf.

| Netz | Adressen |
|---|---|
| Waage-WLAN `wage-net` (AP des Pi, eingebautes WLAN) | Pi `192.168.50.1`, Waage fest `192.168.50.100` |
| Spiele-WLAN `Wage-Spiele` (AP des USB-Sticks, nur im Spiele-Modus) | Pi `192.168.60.1`, Spiel unter `http://192.168.60.1:8001` |
| Haus-WLAN (USB-Stick) bzw. LAN | per DHCP des Routers; Adresse unter Status → Adressen & Geräte |

## Pi

Das Netzwerk verwaltet der Dienst `wage-pi-network` (`pi/network/`). Die Oberfläche speichert nur
Einstellungen (**Einstellungen → Netzwerk**); erst **Jetzt anwenden** übernimmt sie. Der Dienst prüft beim Start
und alle 30 s, ob alles so läuft wie angewendet, und korrigiert nur, was abweicht.

### Modi
- **Nur Waage-WLAN:** AP `wage-net` auf dem eingebauten WLAN. Internet nur über LAN-Kabel.
- **Waage-WLAN + WLAN über USB-Stick:** AP wie oben, zusätzlich verbindet sich der USB-Stick
  mit dem ausgewählten WLAN. Fehlt der Stick, läuft der AP trotzdem.

Einen Modus ohne AP gibt es nicht: die Waage erreicht den Pi (und ihre Updates) nur über den AP.

### Waage-WLAN (AP)
- SSID `wage-net`, Pi-IP `192.168.50.1`, 2,4 GHz (der ESP32 kann nur 2,4 GHz), WPA2-PSK
- Waage: statische IP `192.168.50.100`, API-Ziel `http://192.168.50.1:8000/api/v1/runs`
- **DHCP automatisch:** bevorzugt `.150–.199`; liegt die Waage (laut Heartbeat) oder der AP in diesem Bereich,
  nimmt der Pi den nächsten freien Block
- **Kanal automatisch:** 1, 6 oder 11 – der freieste laut Scan (über den Stick); fest wählbar ist einer davon.
  Gewählt wird nur, wenn der AP ohnehin neu startet; der bisherige Kanal bleibt, solange kein anderer deutlich
  freier ist
- Der AP wird nur neu gestartet, wenn sich an ihm etwas ändert oder er ausgefallen ist. Lädt die
  Waage gerade eine Firmware (`/api/v1/esp-firmware/latest.bin`), wartet eine AP-Änderung, bis sie fertig ist
- Die Profile hängen an der festen MAC der Adapter (wlan0/wlan1 tauschen je nach Boot-Reihenfolge)
- **Name/Passwort ändern:** Ist die Waage online und hat die aktuelle Firmware, zieht sie mit um (siehe
  [Umzug der Waage](#umzug-in-ein-geändertes-waage-wlan)): Der Pi merkt die neuen Daten bei der Waage vor
  (Prüfsumme), stellt den AP um und wartet bis zu 3 Minuten auf ihre Meldung. Dann Freigabe – sonst stellen Pi
  (sofort) und Waage (nach 5 Minuten) von selbst auf die alten Daten zurück. Ist die Waage aus, hat sie eine alte
  Firmware oder ändert sich die IP, geht die Änderung nur mit ausdrücklicher Bestätigung; die Waage muss danach
  über ihren Fallback-AP umgestellt werden

### WLAN für den USB-Stick
- Unter **Einstellungen → Netzwerk → WLAN für den USB-Stick**: gespeicherte WLANs im Dropdown, **Verbinden** /
  **Trennen**, **Bearbeiten**, **Löschen**; neue WLANs über das Formular darunter (mit Scan) speichern
- Der Stick ist immer nur mit dem ausgewählten WLAN verbunden (nur dieses bekommt ein NetworkManager-Profil).
  Ist es weg, versucht er es weiter – er wechselt nicht von selbst zu einem anderen
- Auswahl und Änderungen am ausgewählten WLAN gelten sofort (nur der Stick – vorgemerkte AP-Änderungen bleiben
  vorgemerkt)
- **Verbindung testen** probiert Zugangsdaten auf dem Stick aus, ohne zu speichern (bis ca. 45 s, der Stick ist so
  lange getrennt; danach wird die vorige Verbindung wiederhergestellt). Meldet IP und ob Internet erreichbar ist
- Passwörter: alle Tastaturzeichen außer Umlauten und ß (WPA2-Standard), auch `#`, `!`, `+`, `;`

### Spiele-WLAN
Im Spiele-Modus macht der USB-Stick statt des Haus-WLANs das Spiele-WLAN auf (5 GHz, Kanal 36, oder 2,4 GHz;
Name, Passwort und Band unter **Spiele**). Handys dort erreichen nur die Spiele, nicht die Weboberfläche und nicht
die Waage. Einzelheiten: [Spiele](spiele.md#spiele-wlan).

### Wo die WLAN-Passwörter stehen
- Passwörter von Waage-WLAN und Haus-WLANs stehen **nicht in der Datenbank**, sondern in `pi/data/secrets.json`
  (nur für den Benutzer `wage` lesbar, 0600; daneben `secrets.json.bak` mit dem vorigen Stand). In der Datenbank steht
  nur, dass eins gesetzt ist. So sind sie in keiner Sicherung (Herunterladen, USB-Stick, Kopien vor Updates).
- Die Oberfläche kann ein gespeichertes Passwort auf Knopfdruck anzeigen (`/api/v1/config/network/secret/…`).
- Gespeichert und angewendet sind getrennt (`settings` / `applied`): ein neues Passwort gilt erst nach **Jetzt anwenden**.
- Beim ersten Start nach dem Umstieg verschiebt der Pi vorhandene Passwörter aus der Datenbank dorthin und bereinigt
  die Datenbankdatei (VACUUM). Das passiert auch beim Wiederherstellen einer älteren Sicherung (deren Passwörter gelten).
- Fehlt `secrets.json` (und die `.bak`), holt der Netzwerkdienst die Passwörter aus den installierten
  NetworkManager-Profilen zurück; den AP baut er nie mit leerem Passwort um.
- **Verbindung testen** gibt das Passwort über eine Datei im Arbeitsspeicher (`/dev/shm`, 0600) an den Netzwerkdienst,
  der sie nach dem Lesen löscht.
- Das Passwort des **Spiele-WLANs** bleibt in der Datenbank (es ist ohnehin öffentlich: QR-Code auf OLED und Bildschirm).
- Nicht auf eine Version von vor diesem Umstieg zurückwechseln: die liest die Passwörter nur aus der Datenbank (dort
  sind sie leer).

### Fremde WLAN-Profile
WLAN-Profile, die nicht vom Dienst stammen (z. B. `preconfigured` vom Raspberry Pi Imager), verbinden
sich nicht mehr automatisch, damit sie dem AP oder dem Stick nicht in die Quere kommen.

## Waage

- Die Waage verbindet sich als Client mit dem eingestellten WLAN (im Betrieb `wage-net`), statische IP
  `192.168.50.100`.
- **Fallback-AP:** Klappt die Verbindung nicht (Vorgabe: 12 s Verbindungs-Timeout), macht die Waage ein eigenes WLAN
  auf: SSID `Waage-Config`, Passwort `waagecfg1` (beides im Webinterface änderbar). Von dort aus versucht sie alle
  60 s erneut, sich mit dem WLAN zu verbinden. Im Fallback-AP ist das Webinterface unter der AP-IP der Waage erreichbar.
- API-Ziel: `http://192.168.50.1:8000/api/v1/runs` (Host `192.168.50.1`, Port `8000` = Vorgabe, Pfad `/api/v1/runs`).
- Netzwerk-Änderungen im Webinterface werden gespeichert und erst nach einem Neustart der Waage aktiv.

### Umzug in ein geändertes Waage-WLAN
Ändert sich Name oder Passwort von `wage-net`, zieht die Waage mit um (`wage-esp32/src/wifi_switch.cpp`):
- `POST /api/wifi/switch` (`ssid`, `password`): neue Daten nur **vormerken** (nur im Leerlauf). Die Antwort enthält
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
