# Spiele-Modus (Minispiele)

Der Pi ist entweder **Waage** (Standard) oder **Spielleiter**. Umschalten in der Weboberfläche unter
**Spiele → Spiele-Modus starten**. Der Pi-Bildschirm ist der Spielbildschirm, die Handys der Spieler sind die
Controller. Höchstens 10 Spieler.

## Ablauf

- **Pi-Bildschirm:** springt auf den Spielbildschirm (`http://localhost:8001/host`) mit Raumcode, QR-Codes,
  Spielerliste und Spieleauswahl; „Spiele-Modus beenden“ führt zurück zur Waage. Geleitet wird das Spiel nur
  vom Pi-Bildschirm aus (zum Ausprobieren am Laptop: `WAGE_GAMES_HOST_ANY=1` für den Dienst). Die Spielerkacheln
  zeigen lange Namen zweizeilig (4 je Reihe); kein Raster der Spiele wird breiter als der Bildschirm.
- **Spieler:** Handy ins Spiele-WLAN (QR-Code 1), Spiel öffnen (QR-Code 2 bzw. `http://192.168.60.1:8001`),
  Raumcode und Namen eingeben. Die beiden QR-Codes stehen auch während des Spiels klein in der unteren Leiste des
  Spielbildschirms (für Nachzügler) und im Spiele-Modus oben auf der Seite **Spiele** der Weboberfläche.
- **Anleitung:** Jedes Spiel hat eine kurze Anleitung (Ablauf, Punkte, wer gewinnt). Am Pi-Bildschirm über den
  Knopf „Anleitung“ beim Einstellen vor dem Start und unten links im laufenden Spiel, am Handy über den Knopf oben
  rechts, solange ein Spiel läuft. Die Texte stehen in `pi/games/catalog.py` (`RULES`, abrufbar unter `/api/rules`);
  ein Test prüft, dass die Punktzahlen darin zu den Spielen passen.
- **Punkte** kommen beim Zurückkehren in die Lobby in die Gesamtwertung des Raums.
- **Waage:** misst im Spiele-Modus weiter, Läufe werden gespeichert. Nach einem Neustart des Pi ist er wieder Waage.

### Wiederverbinden

Bricht das WLAN weg oder geht der Bildschirm des Handys aus, geht es mit gleichem Namen weiter:
- Das Handy schickt alle 10 s ein Lebenszeichen und verbindet sich neu, wenn 25 s nichts vom Pi kam; beim Aufwachen
  prüft es sofort (wieder drin nach ein paar Sekunden). Der Pi schließt die tote alte Verbindung im Hintergrund,
  statt bis zu 20 s darauf zu warten.
- Ist der Zugang im Browser weg (z. B. Anmeldefenster neu geöffnet), erkennt der Pi im Spiele-WLAN dasselbe Handy an
  seiner MAC-Adresse (ARP-Tabelle, nur im Speicher; nicht im Haus-WLAN, wo Repeater MACs teilen können): Name und
  Code stehen schon im Formular, und es bekommt seinen Platz samt Punkten sofort zurück.
- Ein anderes Gerät bekommt einen belegten Namen erst, wenn der Spieler getrennt ist.

### Anmeldefenster

Nach dem Verbinden mit dem Spiele-WLAN öffnen Handys das Spiel meist von selbst im Fenster „Im WLAN anmelden“ (wie in
einem Hotel-WLAN; sonst über die Benachrichtigung). Das umgeht die Sperre neuerer Android-Versionen, die Chrome ohne
Berechtigung „Geräte in der Nähe“ nicht ins lokale Netz lassen (`ERR_LOCAL_NETWORK_PERMISSION_MISSING`).
Technik: Der dnsmasq des Spiele-WLANs beantwortet die Prüf-Adressen der Handys mit dem Pi (`network/captive.py`), der
Spieldienst leitet auf Port 80 zum Spiel weiter (`games/portal.py`).

### Spiele-WLAN

- Im Spiele-Modus macht der USB-Stick ein eigenes WLAN auf (Name/Passwort unter **Spiele**, Standard `Wage-Spiele`
  mit Zufallspasswort). Band umschaltbar: **5 GHz** (Standard, Kanal 36, stört die Waage nicht; klappt 5 GHz nicht,
  weicht der Pi auf 2,4 GHz aus) oder **2,4 GHz** für ältere Handys (Kanal weit weg von dem der Waage). Ein Stick
  sendet immer nur auf einem Band.
- Das Haus-WLAN ist so lange getrennt. Kann der Stick kein eigenes WLAN, bleibt er im Haus-WLAN und die Spieler
  kommen darüber. Aus dem Waage-WLAN wird niemand ins Spiel gelassen.
- Im Spiele-WLAN gibt es **nur die Spiele**: Handys dort erreichen die Weboberfläche (Port 8000) und die
  Waage-Konfiguration nicht – sie sehen „Im Spiele-WLAN gibt es nur die Spiele“ mit einem Knopf zum Spiel
  (`backend/games_guard.py`, gesperrt nach Adresse 192.168.60.0/24). Pi-Bildschirm, Waage und Geräte im
  Haus-WLAN/LAN sind davon nicht betroffen. Läuft das Spiele-WLAN nicht und die Gäste spielen über das Haus-WLAN,
  greift die Sperre nicht (dort ist nicht zu unterscheiden, wer Gast ist).

## Die Spiele

Die Kataloge mit Fragen, Wörtern und Karten liegen in `pi/games/data/`.

**Quiz & Schätzfragen** – 5/10/15/20 Fragen, 15/20/30 s, gemischt/nur Auswahl/nur Schätzen.
Auswahlfrage: richtig 500 Punkte + bis zu 500 fürs Tempo. Schätzfrage: nach Nähe 1000/750/500/300, danach 200;
exakt getroffen +250. Die Frage endet früher, wenn alle geantwortet haben; die Auflösung geht nach 12 s von selbst
weiter. Fragen: `quiz_de.json` (bei Auswahlfragen steht die richtige Antwort vorn).

**Stadt-Land-Fluss** – Buchstabe auf dem Bildschirm, alle schreiben am Handy (Kategorien klassisch oder Party,
3/5/8 Runden, 60/90/120 s). Wer alles ausgefüllt hat, ruft „Stopp“ → noch 10 s für alle. Danach wird je Kategorie
**abgestimmt**: Der Bildschirm zeigt die Kategorie, alle tippen am Handy die fremden Antworten an, die raus
sollen. Raus ist eine Antwort, wenn mehr als die Hälfte der anderen Spieler der Runde sie rauswählt (Gleichstand =
bleibt); falscher Anfangsbuchstabe ist automatisch raus. Mit „Fertig“ melden die Spieler, dass sie durch sind
(der Bildschirm zeigt „3/4 fertig“), weiter geht es am Bildschirm. Die Spielleitung kann per Antippen
umentscheiden, das gilt dann vor der Abstimmung. Punkte: einzige gültige Antwort 20, einmalige 10, doppelte 5.
- **Tippfehler:** Antworten, die sich nur durch einen Tippfehler unterscheiden (ab 5 Buchstaben ein Buchstabe anders,
  zu viel, zu wenig oder vertauscht: Tulpe/Tullpe, Tübingen/Tübigen), zählen als doppelt; an der Variante steht
  „≈ wie Tulpe“, und „nicht gleich“ trennt sie wieder (z. B. Hamburg/Homburg).
- **Rechtschreibung:** Bei Land, Tier, Beruf, Essen und Getränk schlägt ein Offline-Wörterbuch (pyspellchecker,
  Deutsch) sehr nahe Korrekturen vor („Tippfehler? → Elefant“); das ändert keine Punkte, abgestimmt wird wie bisher.
  Bei Städten, Flüssen, Namen, Promis und Marken kein Wörterbuch (es kennt zu wenige Eigennamen und schlägt dort
  Unsinn vor). Das Wörterbuch lädt beim Start des Spiels im Hintergrund.

**Montagsmaler** – Einer wählt aus 3 Wörtern und malt am Handy, das Bild erscheint live auf dem Bildschirm, die
anderen raten am Handy (Groß/Klein, Umlaute und ein Tippfehler werden verziehen; „knapp daneben“ sieht nur der
Ratende). Buchstaben-Hinweise bei halber und Dreiviertel-Zeit. Jeder malt 1× oder 2×, 60/90/120 s pro Bild.
Punkte: Rater 100 + bis zu 300 fürs Tempo, Maler 50 je richtigem Rater. Wörter: `montagsmaler_de.json`.

**Wer würde eher …?** (ab 3 Spielern) – Frage auf dem Bildschirm, alle stimmen am Handy für einen Mitspieler
(auch für sich selbst, änderbar bis zur Auflösung). 5/10/15 Fragen, 15/20/30 s. Wer mit der Mehrheit stimmt,
bekommt 100 Punkte (bei Gleichstand zählen alle Meistgenannten). Am Ende: wer am häufigsten genannt wurde.
Fragen: `werwuerde_de.json`.

**Reaktions-Buzzer** – „Achtung“ (LEDs pink pulsierend), nach 2–6 s zufällig das Startsignal – Bildschirm,
LEDs und Handys werden grün. Punkte nach Reihenfolge 300/200/150/100/50, Fehlstart (zu früh gedrückt) −100
(Gesamtpunkte nie unter 0). Gemessen wird am Pi; die Laufzeit des WLANs zu jedem Handy wird per Ping gemessen
und abgezogen, damit ein langsameres Handy keinen Nachteil hat. 5/10/15 Runden.

**Bluff-Quiz** – kuriose Frage, jeder schreibt am Handy eine glaubhafte falsche Antwort (wer aus Versehen die
richtige schreibt, muss sich etwas anderes ausdenken), dann wählen alle die echte Antwort (die eigene Lüge ist
gesperrt). Richtig 500, je reingefallenem Mitspieler 250 für den Lügner. Bei wenigen Spielern mischt der Pi
eigene Lügen dazu. 5/8/12 Fragen, 45/60/90 s zum Lügen. Fragen: `bluff_de.json`.

**Undercover** (ab 4 Spielern) – alle sehen am Handy (antippen) dasselbe geheime Wort, die Undercover ein
ähnliches. Reihum sagt jeder **laut** ein Hinweiswort (Reihenfolge auf dem Bildschirm), dann „Abstimmen“ –
wer die meisten Stimmen hat, fliegt raus und seine Rolle wird gezeigt (Gleichstand: niemand). Bürger gewinnen,
wenn alle Undercover raus sind (je 300), die Undercover, sobald sie nicht mehr in der Unterzahl sind (je 500).
1 oder 2 Undercover (2 ab 7 Spielern). Wortpaare: `undercover_de.json`.

**Tabu** (ab 4 Spielern) – zwei Teams, zufällig aufgeteilt, vor dem Start „Neu mischen“. Reihum erklärt einer
(startet am Handy), sein Team rät laut. Der Erklärer sieht Begriff und verbotene Wörter und tippt „Erraten“ /
„Weiter“; das andere Team sieht dieselbe Karte und drückt „Tabu!“. Erraten +1, Tabu −1. Der Bildschirm zeigt die
aktuelle Karte nicht (das ratende Team schaut hin). Am Ende 100 Punkte je Teampunkt für jedes Mitglied.
60/90/120 s pro Zug, jeder 1× oder 2×. Karten: `tabu_de.json`.

**Heiße Kartoffel** – jede Runde eine Kategorie mit Anfangsbuchstaben (z. B. „Tier mit B“). Wer die Bombe hat,
tippt ein Wort; der Pi prüft Anfangsbuchstaben und ob es schon genannt wurde, dann springt die Bombe zufällig
weiter. Ob es zur Kategorie passt, entscheidet die Runde („Letztes Wort ungültig“ am Bildschirm schickt die Bombe
zurück). Die Zündschnur ist zufällig (kurz 20–40 s, mittel 30–60 s, lang 45–90 s), die LEDs pulsieren immer
schneller. Beim Knall geht der Halter leer aus, alle anderen +100, dazu +20 je Wort. 3/5/8 Runden.

**Werwolf** (5–10 Spieler) – der Pi ist Erzähler, die Rollen stehen geheim am Handy (antippen): Werwölfe (1, ab
7 Spielern 2), Seherin, Hexe, Jäger, Rest Dorfbewohner. **Nacht**: alle tippen gleichzeitig – Werwölfe wählen ein
Opfer (sehen die Wahl des Rudels), die Seherin prüft einen Spieler, alle anderen geben einen Verdacht ab, der
nicht zählt (so verrät niemand durch Tippen seine Rolle). Danach heilt oder vergiftet die Hexe (je einmal), die
anderen tippen „Weiter“. **Morgen**: Tote werden mit Rolle verkündet; stirbt der Jäger, nimmt er jemanden mit.
**Tag**: Diskussion am Tisch, dann „Abstimmen“ am Handy (die meisten Stimmen scheiden aus, Gleichstand niemand).
Das Dorf gewinnt ohne Werwölfe, die Werwölfe, sobald sie nicht mehr in der Unterzahl sind; je 500 Punkte. LEDs
nachts blau.

**4 gewinnt / Tic-Tac-Toe** – zwei Spieler am Handy (vor dem Start auswählen, sonst zufällig), alle anderen
schauen am Bildschirm zu. 1 Runde oder Best of 3, wer anfängt wechselt. 30 s pro Zug, danach Zufallszug.
Punkte: Rundensieg 500, Unentschieden je 200, Sieger des Duells +500.

**Schiffe versenken** – Duell zu zweit (8×8 schnell oder 10×10 klassisch). Flotte am Handy zufällig aufstellen
(„Neu würfeln“, dann „Bereit“), Treffer = nochmal schießen, 30 s pro Schuss. Der Bildschirm zeigt nur Schüsse und
versenkte Schiffe, erst am Ende die ganze Flotte. Sieger 1000 Punkte.

### Kombi-Spiele mit der Waage

Der Pi ist dabei Waage und Spielleiter. Vor dem ersten Kombi-Spiel wählt jeder am Handy seine Person der Waage oder
legt sich neu an – gilt für den ganzen Abend. Das Spiel stellt die Person an der Waage ein und wartet auf ihren
nächsten Lauf (Status „ok“); der Lauf landet ganz normal in Läufen und Bestenliste. Am Ende ist wieder die vorher
aktive Person eingestellt.

**Glücksrad** – dreht sich auf dem Bildschirm und bestimmt, wer an die Waage muss (alle oder die 3 Letzten der
Gesamtwertung), zeigt die Zeit und ob es eine neue Bestzeit ist. Keine Spielpunkte. Wer seinen Lauf gemacht hat,
kommt nicht mehr aufs Rad, bis alle dran waren; dann beginnt von selbst eine neue Runde mit allen („Die 3 Letzten“:
die 3 mit den wenigsten Punkten unter denen, die noch nicht dran waren). Übersprungene bleiben drauf. Gemerkt wird
das nur, solange das Glücksrad läuft.

**Waagen-Duell** – zwei Spieler messen nacheinander, der Schnellere bekommt 500 Punkte (gleich schnell je 200).
Wer nicht kommt, kann übersprungen werden.

**Zeit-Wette** – reihum muss einer an die Waage (jeder einmal, bevor jemand zweimal dran ist), alle anderen tippen
vorher seine Zeit (Bestzeit und letzte Zeit stehen als Hinweis dabei). Nächster Tipp 300, zweiter 200, dritter 100;
auf 0,1 s genau +200. „Anderer Läufer“, wenn jemand nicht kann. 3/5/10 Läufe.

**Team-Staffel** – Personen zuordnen, dann zwei Teams (zufällig, „Neu mischen“). Abwechselnd misst jeder einmal
(oder zweimal); es gewinnt das Team mit der besseren **Durchschnittszeit** (fair bei ungleich großen Teams): je 500
Punkte, die schnellste Einzelzeit +200. „Überspringen“, wenn jemand nicht kann (zählt dann nicht).

## LEDs und OLED im Spiele-Modus

- **LEDs** (Helligkeit „Spiele“ unter **Einstellungen → LEDs**): Lobby lila-türkiser Verlauf rund um den Rahmen;
  läuft die Zeit (Frage, Zug, Malen, Schreiben), zeigt jeder Ring einen Bogen, der von unten zur Mitte oben hin
  kürzer wird (grün → blau → pink, die letzten 5 s blinkend); weißer Blitz, der bei Auflösung/Rundenende von vorne
  nach hinten durch die Ringe läuft; Glücksrad = bremsendes Lauflicht rund um den Rahmen; Bombe blau → pink immer
  schneller pulsierend, Knall (weiß, pink nachglühend) von der Mitte nach außen; türkises Pulsieren = jemand muss an
  die Waage; Werwolf-Nacht blau; bunte Funken zum Endstand. Die grüne Welle nach einem Lauf entfällt im Spiele-Modus
  (das Spiel zeigt das Ergebnis). Sternenhimmel/Energiesparen gibt es dann nicht.
- **OLED:** wechselt alle 4 s zwischen QR-Code Spiele-WLAN (mit Name und Passwort), QR-Code Spielseite mit Raumcode
  und einer Textseite mit großem Raumcode und Adresse. Bleibt an, solange der Modus läuft.
- Der Spieldienst schreibt dafür `games_light` und `games_join` in `app_state`; LED- und OLED-Dienst lesen sie
  (`pi/games/lights.py`, `pi/leds/game_lights.py`, `pi/oled/games_screen.py`).

Ein neues Spiel einbauen: siehe [Entwicklung](entwicklung.md#neues-spiel).
