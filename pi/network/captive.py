"""Anmeldefenster ("Captive Portal") im Spiele-WLAN.

Neuere Android-Versionen lassen Apps wie Chrome nur noch mit der Berechtigung "Geräte in der Nähe" ins lokale
Netz; ohne sie zeigt Chrome ERR_LOCAL_NETWORK_PERMISSION_MISSING statt des Spiels. Das Fenster "Im WLAN anmelden"
gehört zu Android selbst. Dafür beantwortet der dnsmasq des Spiele-WLANs die Adressen, mit denen Handys prüfen,
ob sie ins Internet kommen, mit der Adresse des Pi. Der Spieldienst antwortet dort auf Port 80 mit einer
Weiterleitung zum Spiel (games/portal.py). Die Handys halten das Spiele-WLAN dann für ein WLAN mit Anmeldeseite
und öffnen das Spiel darin von selbst.

Umgebogen werden nur diese Prüf-Adressen. Die Datei liegt nur während des Spiele-Modus in dnsmasq-shared.d; sie
gilt für jeden dnsmasq, den NetworkManager dann (neu) startet, also auch für den des Waage-WLANs - die Waage
nutzt keine dieser Adressen.
"""
from __future__ import annotations

FILE_NAME = "wage-captive.conf"

# Prüf-Adressen der Betriebssysteme (Android, Hersteller-Varianten, iPhone, Windows, Firefox, Linux)
CHECK_DOMAINS = (
    "connectivitycheck.gstatic.com", "connectivitycheck.android.com", "clients1.google.com", "clients3.google.com",
    "www.google.com", "play.googleapis.com", "www.gstatic.com",
    "connect.rom.miui.com", "conn1.oppomobile.com", "connectivitycheck.platform.hicloud.com",
    "captive.apple.com", "www.apple.com", "www.appleiphonecell.com",
    "www.msftconnecttest.com", "www.msftncsi.com", "detectportal.firefox.com", "nmcheck.gnome.org",
)


def dns_text(ip: str) -> str:
    return ("# wage-Netzwerkdienst: Anmeldefenster im Spiele-WLAN (network/captive.py)\n"
            f"address=/{'/'.join(CHECK_DOMAINS)}/{ip}\n")
