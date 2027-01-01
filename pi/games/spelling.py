"""Tippfehler erkennen (Stadt-Land-Fluss): aehnliche Schreibweisen und ein Offline-Woerterbuch.

- similar(): Zwei Antworten gelten als gleich, wenn sie sich nur durch einen Tippfehler unterscheiden (ab 5 Buchstaben
  ein Buchstabe anders, eingefuegt, weggelassen oder vertauscht: Tulpe/Tullpe, Hamburg/Hambrug). Braucht kein
  Woerterbuch.
- hint(): Korrekturvorschlag aus dem deutschen Woerterbuch von pyspellchecker (rund 340.000 Woerter, offline), aber nur,
  wenn es eine sehr nahe Korrektur kennt. Unbekannte Woerter ohne nahen Vorschlag (viele Namen, kleine Orte) bleiben
  unmarkiert. Das Woerterbuch wird beim Start des Spiels im Hintergrund geladen (auf dem Pi ein, zwei Sekunden); bis
  dahin gibt es eben keine Vorschlaege. Fehlt das Paket, laeuft alles ohne Vorschlaege weiter.
"""
from __future__ import annotations

import re
import threading

_checker = None
_loading = False
_pinned = False             # Tests haben ein eigenes Woerterbuch eingesetzt: Laden im Hintergrund ueberschreibt es nicht
_lock = threading.Lock()
_hints: dict[str, str | None] = {}

WORD = re.compile(r"[A-Za-zÄÖÜäöüß]+")
MIN_HINT_LEN = 4            # kuerzere Woerter nicht anmerken (zu viele Fehlalarme)
MIN_SIMILAR_LEN = 5         # ab dieser Laenge zaehlt ein Tippfehler als gleiche Antwort


def fold(text: str) -> str:
    """Vergleichsform: klein, Umlaute als ae/oe/ue, ss, nur Buchstaben und Ziffern (Baer = Bär, "New York" = newyork)."""
    t = (text or "").casefold()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return "".join(ch for ch in t if ch.isalnum())


def distance(a: str, b: str) -> int:
    """Tippfehler-Abstand: Einfuegen, Weglassen, Ersetzen und Vertauschen zweier Nachbarn zaehlen je 1."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > 2:
        return 3                 # genauer muss es hier nie werden
    d = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        d[i][0] = i
    for j in range(lb + 1):
        d[0][j] = j
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            cost = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[la][lb]


def similar(a: str, b: str) -> bool:
    """Nur ein Tippfehler Unterschied (oder gleich)? Kurze Woerter muessen exakt passen (Hund/Hand)."""
    fa, fb = fold(a), fold(b)
    if not fa or not fb:
        return False
    if fa == fb:
        return True
    return min(len(fa), len(fb)) >= MIN_SIMILAR_LEN and distance(fa, fb) <= 1


# --- Woerterbuch ----------------------------------------------------------------------------------
def _load() -> None:
    global _checker, _loading
    try:
        from spellchecker import SpellChecker
        checker = SpellChecker(language="de", distance=1)
    except Exception as e:  # Paket fehlt oder Woerterbuch kaputt: dann eben ohne Vorschlaege
        print(f"games spelling: kein Woerterbuch ({e})", flush=True)
        checker = None
    with _lock:
        if not _pinned:
            _checker = checker
        _loading = False


def warm_up() -> None:
    """Woerterbuch im Hintergrund laden (einmal je Prozess)."""
    global _loading
    with _lock:
        if _checker is not None or _loading or _pinned:
            return
        _loading = True
    threading.Thread(target=_load, name="spelling", daemon=True).start()


def set_checker(checker) -> None:
    """Fuer Tests: eigenes Woerterbuch einsetzen (None = keins); das Laden im Hintergrund ueberschreibt es nicht."""
    global _checker, _pinned
    with _lock:
        _checker = checker
        _pinned = True
        _hints.clear()


def ready() -> bool:
    return _checker is not None


def correction(word: str) -> str | None:
    """Sehr nahe Korrektur eines unbekannten Worts (klein geschrieben) oder None."""
    checker = _checker
    w = (word or "").lower()
    if checker is None or len(w) < MIN_HINT_LEN or w in checker:
        return None
    try:
        c = checker.correction(w)
    except Exception:
        return None
    return c if c and c != w and distance(fold(c), fold(w)) <= 1 else None


def hint(answer: str) -> str | None:
    """Korrigierte Fassung einer Antwort ("Tullpe" -> "Tulpe") oder None, wenn nichts anzumerken ist."""
    if _checker is None or not (answer or "").strip():
        return None
    if answer in _hints:
        return _hints[answer]

    def fix(m: re.Match) -> str:
        token = m.group(0)
        c = correction(token)
        if c is None:
            return token
        return c[:1].upper() + c[1:] if token[:1].isupper() else c

    fixed = WORD.sub(fix, answer)
    result = fixed if fixed != answer else None
    _hints[answer] = result
    return result


def same_answer(a: str, b: str, use_dictionary: bool = True) -> bool:
    """Gleiche Antwort trotz Tippfehler: aehnlich geschrieben oder (mit Woerterbuch) auf dasselbe Wort korrigiert,
    z.B. Tullpe und Tulppe."""
    if similar(a, b):
        return True
    if not use_dictionary:
        return False
    ha, hb = hint(a), hint(b)
    if ha is None and hb is None:
        return False
    return fold(ha or a) == fold(hb or b)
