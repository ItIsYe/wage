# LED-Rahmen am Pi

Der Dienst `wage-pi-leds` steuert den WS2812B-Rahmen (4 Ringe, eine Kette an GPIO 18). Einstellungen unter
**Einstellungen → LEDs**. Die LEDs der Waage selbst: siehe [Firmware](firmware.md#led-muster).

## Zustände und Muster

| Zustand | Muster (Vorgabe, unter **Einstellungen → LEDs** wählbar) |
|---|---|
| Pi startet | Weiß hochdimmen (fest) |
| Waage online | Regenbogen rund um den Rahmen |
| Waage offline | Atmen in Lila |
| Nach einem Lauf (5 s) | Welle rundum in Grün |
| Power-Save (Energiesparen) | Sternenhimmel wie an der Waage (wenige Sterne aus je 3 Pixeln, gedämpft in sanften Farben, leicht flimmernd) |
| Fehler (Datenbank nicht lesbar) | Pink (fest) |
| Spiele-Modus | Lila/türkis, Countdown-Bogen, Lauflicht, Funken (siehe [Spiele](spiele.md#leds-und-oled-im-spiele-modus)) |
| Testlicht | Erstes Pixel weiß, Verlauf in Laufrichtung (aus der LED-Konfiguration, max. 2 min) |

Farben: Das Gehäuse ist kupferfarben, Rot-, Orange- und Gelbtöne gehen darauf unter. Die festen Farben (Offline,
Fehler, Spiel-Lichter) sind deshalb kühle Töne; frühere Vorgaben (Offline gelb), die nie geändert wurden, werden
beim Start ersetzt. Regenbogen, Sternenhimmel und Party-Funken nutzen weiter alle Farben.

Muster zur Auswahl: Regenbogen, Regenbogen-Tiefe (vorne → hinten), Atmen, Dauerlicht, Welle rundum, Tiefenwelle,
Rundlauf (drei kreisende Punkte, Ring für Ring versetzt), Füllstand (unten → oben), Scanner (links ↔ rechts),
Sternenhimmel, Aus. Muster mit Farbe nehmen die Farbe des Zustands.

Die Seite zeigt, welcher Zustand gerade an den LEDs läuft (Zeile „aktiv“) – Änderungen an anderen Zeilen sieht
man am Rahmen nur über „▶ Vorschau“ oder wenn der Zustand eintritt. Ungespeicherte Änderungen zeigt eine Leiste am
unteren Rand (Speichern / Verwerfen).

Der Dienst zeichnet in festem Takt: 25 Bilder/s, solange der Pi das schafft (sonst langsamer, höchstens 80 ms je
Bild); im Power-Save wie die Waage alle 120 ms. Er läuft mit etwas Vorrang (`Nice=-5`).

## Helligkeit und Strombegrenzung

- Jeder Zustand (Waage online, Waage offline, Nach einem Lauf, Power-Save, Spiele, Boot, Fehler) hat einen
  eigenen Regler, der die Helligkeit des Streifens direkt festlegt (0–255); die Farben des Musters laufen voll.
  Die globale Helligkeit gilt nur für das Testlicht. Beim Sternenhimmel entspricht der Regler „Power-Save“ ≈ 23 der
  Waage (dort 90 % Standby-Helligkeit); Vorgabe 23.
- **Strombegrenzung:** höchster geschätzter LED-Strom (Vorgabe 1200 mA, 0 = keine Begrenzung). Sie schützt den Pi
  vor Unterspannung, weil Pi und LEDs an derselben Stromquelle hängen. Drosselt sie gerade die Helligkeit, steht das
  mit Soll- und Ist-Wert auf der Seite (höhere Regler bringen dann erst mit höherem Grenzwert mehr Licht).
- Meldet der Pi Unterspannung, senkt der Dienst die Grenze schrittweise (je Meldung auf 75 %, bis 30 %) und hebt
  sie nach 5 Minuten ohne Unterspannung wieder an (+10 % je Minute).
- Ruhige Animationen: Die Strombegrenzung dimmt atmende und wandernde Muster als Ganzes (gerechnet wird mit dem
  hellsten Bild der letzten 15 s) statt sie oben abzuschneiden. Die Helligkeit rechnet der LED-Dienst selbst auf die
  Farben, mit Zwischenstufen, die über die Pixel verteilt werden (Dithering) – so wird es auch bei wenig Helligkeit
  stufenlos heller und dunkler.

## Rahmen-Modell und Pixelzuordnung

Die Effekte wissen, wo jedes Pixel sitzt: `pi/leds/models/v42.json` beschreibt den Rahmen (Front, Heck, vier
LED-Ringe hintereinander, Ringe 2 und 3 mit Lücken). Unter **Einstellungen → LEDs**:

- **3D-Ansicht** (ziehen = drehen, Mausrad/zwei Finger = zoomen): *Live* zeigt, was die LEDs gerade zeigen,
  *Vorschau* ein gewähltes Muster oder Spiele-Licht, *Zuordnung* das Testlicht-Muster. Mit „Vorschau auch an den
  LEDs“ (Standard an) zeigen die echten LEDs während der Vorschau dasselbe Muster mit den gerade eingestellten
  Werten (Muster, Farbe, Helligkeit, Zuordnung – auch ungespeichert); beim Verlassen der Vorschau oder der Seite
  kehren sie zum normalen Muster zurück (spätestens nach 30 s).
- **Pixel je Ring / Abschnitt** als Baum: Ring 1, Ring 2 mit Abschnitt 1–3 darunter, Ring 3 mit Abschnitt 1–3,
  Ring 4 (Nummern wie im CAD `COB_<ring>_<abschnitt>`). Je Eintrag **Start** und **Ende** (erste und letzte
  Pixelnummer, durchgehend über die ganze Kette gezählt, 1 = erstes Pixel am Pi), dazu die Richtung (von vorne
  gesehen) und bei den ganzen Ringen der Startpunkt (Anteil des Umlaufs, 0 % = rechts Mitte). Angesteuert werden nur
  die Pixel zwischen Start und Ende; Pixel dazwischen bleiben aus (zum Ausklammern den nächsten Start später setzen).
  Ein leerer Start schlägt das vorige Ende + 1 vor. **Pixel gesamt** ergibt sich aus dem höchsten Ende.
  Überschneidungen werden angezeigt und nicht gespeichert.
- Ein Klick auf einen Abschnitt im Modell wählt ihn aus, beim ganzen Ring setzt ein zweiter Klick dort den Startpunkt.
- **Testen** (je Abschnitt), **Ring testen** (alle Abschnitte eines Rings) und **Alle Abschnitte testen**: an den
  echten LEDs leuchten genau die eingetragenen Pixel, auch vor dem Speichern – Pixel „Start“ weiß, der Rest in der
  Farbe des Abschnitts; nochmal drücken = aus, geänderte Zahlen werden sofort übernommen. Die 3D-Ansicht
  („Zuordnung“) zeigt dasselbe an der Stelle, an der das Modell die Pixel vermutet. **Pixel suchen**: eine Nummer
  leuchtet weiß (davor rot, danach grün), auch wenn sie ausgeklammert ist.
- Vorgabe ohne Einstellung: Pixel pro Streifen (80,80,82,82) = Pixel pro Ring, auf die Abschnitte nach Länge
  verteilt, Reihenfolge Ring 1 → Ring 4, im Uhrzeigersinn.
- Ältere Stände (Pixel pro Streifen + Ring je Streifen) werden beim ersten Öffnen in Bereiche je Abschnitt umgerechnet.

### Neue Modell-Version

Neue Version (z. B. V43): STEP-Datei mit denselben Teilenamen (`COB_<ring>_<abschnitt>` für die
LED-Hüllräume, `*_Front`, `*_Heck`) auf einem Entwicklungsrechner umrechnen und als JSON einchecken
(das Werkzeug läuft nicht auf dem Pi):

```bash
pip install cadquery-ocp
python pi/tools/step_to_led_model.py V43_LED_intern.step pi/leds/models/v43.json --name V43
```
