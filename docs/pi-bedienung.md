# Raspberry Pi: Bedienung

## Weboberfläche

Eine Oberfläche für Pi-Bildschirm (1024 × 600, Kiosk), Laptop und Handy (`pi/frontend/`), erreichbar unter
`http://<Pi-IP>:8000`:
- **Seitenleiste** mit *Betrieb* (Übersicht, Läufe, Statistik, Personen, Spiele) und *System* (Status, Einstellungen,
  Waage = Weboberfläche der Waage, Firmware = OTA-Update der Waage). Auf schmalen Bildschirmen (Pi-Bildschirm) eine
  schmale Leiste mit Symbol und kurzem Text; auf dem Handy unten eine Leiste (Übersicht, Läufe, Personen, Statistik,
  *Mehr* öffnet das ganze Menü). Der Zustand der Waage steht immer unten in der Seitenleiste bzw. oben.
- **Übersicht:** letzter Lauf groß mit Verlauf der letzten Läufe, Waage und aktive Person, Kennzahlen von heute,
  letzte Läufe. Zeiten in Sekunden (3,624 s).
- **Läufe:** Filter wirken sofort; Person und Notiz direkt in der Zeile ändern – „Speichern“ erscheint nur in
  geänderten Zeilen. Läufe lassen sich auch von Hand eintragen und als CSV exportieren.
- **Status** (Reiter Gesundheit, Steuerung, Protokolle, Sicherung, Adressen & Geräte) und **Einstellungen** (Reiter
  Netzwerk, LEDs, Bildschirm & Energie, Ton, Update) sind in Reiter geteilt; der gewählte Reiter steht in der
  Adresse, z. B. `/status#backup`, `/config#update`.
- Rückmeldungen erscheinen unten als kurze Einblendung. Gestaltung: `static/style.css` (Farben/Abstände als
  CSS-Variablen), Symbole als SVG in `templates/base.html`, Schrift Inter liegt bei (`static/fonts`, OFL – auch
  ohne Internet; der Spieldienst liefert sie unter derselben Adresse aus).

## Pi-Bildschirm, Desktop und Steuerung

- **Zum Pi-Desktop:** Status → Steuerung → „Pi-Bildschirm“ → *Zum Pi-Desktop* beendet die Waage-Oberfläche (Kiosk);
  darunter erscheint der normale Pi-Desktop. Von Handy/Laptop aus lässt sich der Kiosk dort auch wieder starten.
- **Zurück zur Oberfläche:** Symbol **Waage-Oberfläche** auf dem Desktop (oder im Startmenü).
- **Dienste neu starten:** Symbol **wage-Dienste neu starten** auf dem Desktop oder Status → Steuerung → *Dienste neu
  starten* (LEDs, OLED, Bildschirmschoner, Backend; der Pi bleibt an). Gleiches Skript: `pi/scripts/restart_services.sh`.
- Die Symbole legt `pi/scripts/install_desktop_shortcuts.sh` an (läuft bei Installation und jedem Update).
- **Neu starten / Herunterfahren** des Pi: Knöpfe unter Status → Steuerung.
- **Waage neu starten:** Status → Steuerung → *Waage neu starten*. Die Waage nullt beim Start neu (vorher nichts
  auflegen); die Seite wartet, bis sie sich mit neuer Boot-ID zurückmeldet. Ist die Waage nicht erreichbar, hilft
  nur Strom aus/an.
- **Debug-Modus** (Schalter unter Status → Steuerung): Bildschirm, LEDs und OLED bleiben an, kein Auto-Shutdown –
  zum Arbeiten am Pi.
- **Erreichbar unter:** Status → Adressen & Geräte → *Oberfläche erreichbar unter* listet die Adresse je Netz (LAN,
  WLAN über den USB-Stick, Waage-WLAN). Der QR-Code auf dem OLED zeigt die erste (LAN vor Haus-WLAN vor Waage-WLAN).
- Nach einem Neustart des Pi startet die Waage-Oberfläche wieder automatisch.

## Gesundheit und Protokolle

- **Gesundheit des Pi** (Status → Gesundheit): Spannung (Unterspannung jetzt / seit dem Start), Temperatur,
  Drosselung, Arbeitsspeicher, SD-Karte, Datenbankgröße, Laufzeit, Strombegrenzung der LEDs und je Dienst Zustand,
  Startzeit und Neustarts. Hinweise (z. B. Unterspannung) erscheinen zusätzlich als Banner auf allen Seiten.
  **Quittieren** im Banner blendet die gerade angezeigten Hinweise bis zum nächsten Neustart aus (auf allen Geräten);
  ein neuer Hinweis – z. B. Unterspannung *jetzt* nach „seit dem Start“ – erscheint wieder. Unter Status steht weiter alles.
- **Protokolle ohne SSH** (Status → Protokolle): letzte Zeilen je Dienst aus dem Journal (das Backend liest es über
  die Gruppe `systemd-journal`, steht in seiner Unit) sowie `update.log` und `network.log`; „nur Fehler/Warnungen“
  filtert.
- **Unterspannung:** Meldet die Firmware des Pi Unterspannung (Netzteil zu schwach), senkt der LED-Dienst seine
  Strombegrenzung schrittweise (je Meldung auf 75 %, bis 30 %) und hebt sie nach 5 Minuten ohne Unterspannung
  wieder an (+10 % je Minute).

## Ton am Pi-Bildschirm

Kurze Töne über die Lautsprecher des Bildschirms, im Kiosk-Browser erzeugt (`frontend/static/sounds.js`, keine
Dateien). Nur der Pi-Bildschirm spielt, nicht Handy oder Laptop. Einstellungen unter **Einstellungen → Ton**:
Ton an/aus, Lautstärke, Bereiche einzeln, **Testton am Pi** (auch von Handy/Laptop aus).

| Bereich | Töne |
|---|---|
| Spiele (Spielbildschirm) | Spieler kommt dazu, Spielstart, Countdown in den letzten 5 s, Auflösung, Buzzer, Startsignal, Bombe tickt immer schneller und explodiert, Glücksrad, Nacht (Werwolf), ab an die Waage, Siegerfanfare |
| Waage | neuer Lauf (anderer Ton bei Lauf mit Fehler) |
| System-Hinweise | Waage offline / wieder da, Fehler von LEDs oder OLED, Update fertig / fehlgeschlagen |

Die Spieltöne folgen dem Lichtzustand der LEDs (`games/lights.py`). Der Kiosk startet Chromium mit
`--autoplay-policy=no-user-gesture-required`, sonst bliebe er bis zur ersten Berührung stumm. Kommt beim Testton
nichts: am Pi den Audio-Ausgang auf HDMI stellen (Lautsprecher-Symbol auf dem Desktop oder
`sudo raspi-config` → System Options → Audio).

## Energiesparen und Auto-Shutdown

„Inaktiv“ heißt: kein Lauf **und** keine Bedienung (Touch/Maus/Tastatur am Pi, Bedienung der Weboberfläche,
Umschalten der Betriebsart). Läufe stehen in `last_run_received_at`, Bedienung in `last_activity_at`.
Einstellungen unter **Einstellungen → Bildschirm & Energie**.

- Nach X Minuten Inaktivität → Energiesparen: Bildschirm schwarz (bzw. aus), LEDs Sternenhimmel, OLED aus
  (Vorgabe 1 Minute; 0 = aus). Entschieden wird an einer Stelle (Bildschirm-Dienst, `common/power.py`); LEDs und
  OLED folgen ihm, damit alles gleichzeitig dunkel und wieder hell wird. Ein Lauf oder eine Bedienung weckt LEDs und
  OLED sofort. Läuft der Bildschirm-Dienst nicht, rechnen LEDs und OLED selbst.
- Innerhalb von X Minuten nach einer selbst erkannten Berührung bleibt der Bildschirm immer an (auch wenn die
  Datenbank anderes meldet). Zusätzlich meldet der Kiosk Berührungen selbst an den Pi (höchstens alle 20 s) – so
  bleibt der Bildschirm in der Bedienung an, auch wenn der Dienst das Touch-Gerät nicht findet. Jeder Wechsel steht
  mit Grund im Journal: `journalctl -u wage-pi-screen-save | grep Bildschirm`. Ohne SSH: **Eingabegeräte prüfen**
  zeigt, welche Geräte der Kernel meldet, welche der Dienst beobachtet und die Bildschirm-Zeilen der Boot-Konfiguration.
- Nach Y Minuten Inaktivität (insgesamt, nicht zusätzlich zu X; Vorgabe **10**, 0 = aus) → der Pi fährt herunter
  (OLED zeigt eine Meldung).
- In den ersten Minuten nach dem Start greifen weder Energiesparen noch Auto-Shutdown (Schonfrist).
- Ein Touch auf den Bildschirm (oder Maus/Tastatur) startet die Zeit neu und weckt ihn sofort (ein HDMI-Monitor
  braucht danach meist 1–3 s, bis er das Signal wieder anzeigt). Die Einstellungen zeigen, welche Geräte erkannt
  wurden, wann zuletzt bedient wurde und ob der Touch verschwindet, während der Bildschirm aus ist (manche Monitore
  schalten ihn im Standby mit ab).
- **Schwarzbild** (Vorgabe) legt im Kiosk eine schwarze Fläche über die Seite, der Monitor bleibt an und sein Touch
  aktiv – eine Berührung nimmt sie sofort weg, ohne auf der Seite etwas auszulösen. **Monitor ausschalten** schaltet
  das HDMI-Signal ab (spart mehr Strom); Monitore, die dabei ihren Touch mit abschalten, lassen sich dann nicht per
  Touch wecken. Beim Auto-Shutdown geht der Monitor immer ganz aus.
- Beim Schwarzbild dreht der Pi zusätzlich die Helligkeit des Monitors per DDC/CI auf 0 (abschaltbar, braucht
  `ddcutil` und einen Monitor mit DDC/CI). Der alte Wert kommt beim Aufwachen zurück – auch nach einem Neustart, beim
  Beenden des Dienstes und vor dem Auto-Shutdown, weil sich der Monitor die Helligkeit selbst merkt. Ob es klappt,
  steht in den Einstellungen („Helligkeit per DDC/CI“).
- **Debug-Modus:** alles bleibt an, kein Auto-Shutdown.
- **Spiele-Modus:** Bildschirm bleibt an; verbundene Spieler zählen als Bedienung, der Auto-Shutdown greift erst,
  wenn so lange niemand spielt.

## Läufe und Personen

Läufe tragen `age_ms` (so lange lag die Messung beim Absenden zurück; die Waage puffert Läufe, wenn der Pi offline
ist). Der Pi speichert den Messzeitpunkt (`measured_at`) und ordnet den Lauf der Person zu, die **zu diesem
Zeitpunkt** aktiv war (Tabelle `person_activations`), nicht der beim Eintreffen aktiven. Läufe ohne `age_ms`
bekommen die aktuell aktive Person – außer sie stammen aus einem früheren Start der Waage (nach einem Neustart aus
ihrem Speicher nachgereicht, Boot-ID anders als im letzten Heartbeat): dann ist die Messzeit unbekannt, sie bekommen
die Person **Unbekannt** und die Notiz „Messzeit unbekannt … – Person bitte prüfen“ (zuordnen unter **Läufe**).
In den Waagen-Spielen zählt nur ein Lauf, der nach Beginn des Spielzugs gemessen wurde.

## Datenbank und Sicherung

SQLite: `pi/data/wage_pi.sqlite3` (nicht im Repo).

| Tabelle | Inhalt |
|---|---|
| `runs` | alle Messläufe |
| `devices` | bekannte Waagen (ESP32) |
| `persons` | Personen |
| `app_state` | Einstellungen und Zustand (Schlüssel/Wert) |
| `person_activations` | wann welche Person aktiv gesetzt wurde |

Sicherungen (**Status → Sicherung**):
- automatisch einmal am Tag (kurz nach dem Start des Pi, danach alle 6 h geprüft) auf die SD-Karte
  (`pi/data/backups/`, höchstens 10) und – falls ein USB-Stick steckt – zusätzlich dorthin (Ordner `wage-backups`,
  höchstens 30). Schlägt die automatische Sicherung fehl, versucht der Pi es nach etwa einer Stunde erneut,
- vor jedem Update und vor jedem Wiederherstellen,
- von Hand: **Herunterladen** (Handy/Laptop), **Auf USB-Stick sichern**, **Jetzt auf SD-Karte sichern**,
- WLAN-Passwörter sind in keiner dieser Sicherungen. **mit Passwörtern (für neue SD-Karte)** lädt eine Datei, in der
  sie zusätzlich stehen (nur in dieser heruntergeladenen Datei, `app_state backup_secrets`); beim Wiederherstellen
  kommen sie zurück nach `secrets.json`. Eine Sicherung ohne Passwörter behält beim Wiederherstellen die
  bisherigen dieses Pi; auf einer neuen SD-Karte müssen sie dann neu eingegeben werden,
- **Wiederherstellen** aus einer heruntergeladenen Datei ersetzt alle Läufe, Personen und Einstellungen
  (die Datei wird vorher geprüft, der jetzige Stand gesichert).

Kopiert wird immer über die SQLite-Backup-Schnittstelle (im WAL-Modus fehlten in einer einfachen Dateikopie evtl. die
neuesten Läufe). Als USB-Stick zählt ein unter `/media` oder `/mnt` eingehängtes `/dev/sd*`-Gerät.
