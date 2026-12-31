#!/usr/bin/env python3
"""Pruefung der Weboberflaeche ohne Browser (CI und lokal: python scripts/check_frontend.py).

1. Syntax aller Skripte (node --check), falls node vorhanden ist.
2. Jede Seite (Vorlage unter frontend/templates) laedt core.js und ihr eigenes Skript. Fuer jede Seite wird geprueft,
   dass alle Funktionen, die in onclick/onchange/... aufgerufen werden - in der Vorlage selbst oder in HTML, das die
   Skripte der Seite erzeugen -, in einem der geladenen Skripte definiert sind. Seit app.js in Seiten-Skripte geteilt
   ist, faellt ein fehlender Knopf-Handler sonst erst beim Klicken auf.
3. Kein Seiten-Skript ruft Funktionen eines anderen Seiten-Skripts auf (die gibt es auf seiner Seite nicht).
Rueckgabe: 0 = in Ordnung, 1 = Fehler (mit Liste).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

PI = Path(__file__).resolve().parents[1]
TEMPLATES = PI / "frontend" / "templates"
STATIC = PI / "frontend" / "static"
GAMES_STATIC = PI / "games" / "static"

SCRIPT_SRC = re.compile(r'<script[^>]*\bsrc="/static/([^"?]+)')
HANDLER = re.compile(r'\bon(?:click|change|input|submit|keydown|keyup|blur|focus)\s*=\s*"([^"]*)"')
CALL = re.compile(r'(?<![\w.$])([A-Za-z_$][\w$]*)\s*\(')
DEFINED = re.compile(r'(?:^|\n)\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\('
                     r'|(?:^|\n)(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*='
                     r'|window\.([A-Za-z_$][\w$]*)\s*=')
ALLOWED = {
    "if", "for", "while", "switch", "return", "typeof", "function", "new", "catch", "confirm", "alert", "fetch",
    "setTimeout", "setInterval", "clearTimeout", "clearInterval", "encodeURIComponent", "decodeURIComponent",
    "Number", "String", "JSON", "Math", "parseInt", "parseFloat", "Date", "Array", "Object", "Boolean", "Promise",
    "event", "this", "isNaN", "requestAnimationFrame", "URLSearchParams", "Set", "Map", "Error", "EventSource",
    "AbortController", "Image", "FormData", "Blob", "await", "async", "of", "in",
}


def defined_names(text: str) -> set[str]:
    return {next(g for g in m.groups() if g) for m in DEFINED.finditer(text)}


def handler_calls(text: str) -> set[str]:
    calls = set()
    for m in HANDLER.finditer(text):
        calls |= {c for c in CALL.findall(m.group(1)) if c not in ALLOWED}
    return calls


def base_scripts() -> list[str]:
    base = (TEMPLATES / "base.html").read_text()
    head, _, _ = base.partition("{% block scripts %}")
    return SCRIPT_SRC.findall(head)


def main() -> int:
    errors: list[str] = []

    node = shutil.which("node")
    js_files = sorted(STATIC.glob("*.js")) + sorted(GAMES_STATIC.glob("*.js"))
    if node:
        for f in js_files:
            done = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
            if done.returncode != 0:
                errors.append(f"{f.relative_to(PI)}: Syntaxfehler\n{done.stderr.strip()}")
    else:
        print("Hinweis: node fehlt - Syntaxpruefung der Skripte uebersprungen")

    base = base_scripts()
    if "core.js" not in base:
        errors.append("base.html laedt core.js nicht")
    sources = {f.name: f.read_text() for f in STATIC.glob("*.js")}
    page_scripts = sorted(n for n in sources if n.startswith("page-"))
    shared = set(base)

    for tpl in sorted(TEMPLATES.glob("*.html")):
        if tpl.name == "base.html":
            continue
        text = tpl.read_text()
        loaded = base + SCRIPT_SRC.findall(text)
        missing = [s for s in loaded if s not in sources]
        if missing:
            errors.append(f"{tpl.name}: Skript fehlt: {', '.join(missing)}")
            continue
        names = set().union(*(defined_names(sources[s]) for s in loaded))
        calls = handler_calls(text)
        for s in loaded:
            calls |= handler_calls(sources[s])          # in den Skripten erzeugtes HTML mit onclick
        for name in sorted(calls - names):
            errors.append(f"{tpl.name}: Handler ruft {name}() auf, das auf dieser Seite nicht definiert ist")

    shared_names = set().union(*(defined_names(sources[s]) for s in shared if s in sources))
    own = {p: defined_names(sources[p]) for p in page_scripts}
    for p in page_scripts:
        other = set().union(*(own[q] for q in page_scripts if q != p)) - own[p] - shared_names
        used = {c for c in CALL.findall(re.sub(r"//[^\n]*", "", sources[p]))}
        for name in sorted(used & other):
            errors.append(f"{p}: ruft {name}() aus einem anderen Seiten-Skript auf")

    if errors:
        print("Weboberflaeche: Fehler gefunden")
        for e in errors:
            print(" -", e)
        return 1
    print(f"Weboberflaeche in Ordnung ({len(js_files)} Skripte, {len(list(TEMPLATES.glob('*.html'))) - 1} Seiten)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
