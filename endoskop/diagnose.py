"""Textbericht für unbekannte Kameras: python3 -m endoskop.diagnose

Verändert nichts an WLAN oder Kamera. Der Bericht enthält keine MAC-Adressen und keine WLAN-Namen."""
import argparse
import platform
import re
import socket
import sys
import time

from . import kamera, protokolle, wlan
from .griff import Griff

TCP_PORTS = (80, 81, 443, 554, 7060, 7070, 8080, 8081, 8192, 36299)
UDP_GRUESSE = tuple((port, protokolle.WIFIVIEW_START) for port in (8030, 8031, 8032))


def bereinigen(text):
    """Entfernt MAC-Adressen; Linux benennt USB-WLAN-Geräte nach ihrer MAC."""
    text = re.sub(r"\b(wlx|enx)[0-9a-fA-F]{12}\b", r"\1…", text)
    return re.sub(r"\b([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b", "(MAC entfernt)", text)


def _udp_antworten(netz, ip):
    antworten = {}
    with netz.udp() as sock:
        for _ in range(3):
            for port, gruss in UDP_GRUESSE:
                try:
                    sock.sendto(gruss, (ip, port))
                except OSError:
                    pass
            ende = time.monotonic() + 0.4
            while time.monotonic() < ende and netz.warte([sock], ende - time.monotonic()):
                try:
                    daten, (absender, port) = sock.recvfrom(65536)
                except OSError:
                    continue
                if absender == ip:
                    antworten.setdefault(port, daten[:32])
    return antworten


def _messen(familie, bilder, dauer=3.0):
    anzahl, groesse, beginn = 0, 0, time.monotonic()
    while time.monotonic() - beginn < dauer:
        try:
            bilder = familie.bilder(0.2)
        except OSError:
            break
        anzahl += len(bilder)
        groesse += sum(map(len, bilder))
    vergangen = max(0.001, time.monotonic() - beginn)
    return anzahl / vergangen, groesse // max(1, anzahl)


def griff_bericht(ip, geraet, dauer=8.0):
    """Hört auf die Tasten am Griff; gesendet wird nur die Informationsabfrage aus griff.py."""
    tasten = []
    griff = Griff(tasten.append, ip=ip, interface=geraet)
    griff.start()
    time.sleep(dauer)
    bereit = griff.empfangsbereit
    griff.stop()
    if not bereit:
        return ["Griff: UDP-Port 20000 ist belegt. Läuft das Endoskop-Programm noch?"]
    return [f"Modell: {griff.modell or 'keine Antwort'}", f"Tasten: {', '.join(tasten) or 'keine empfangen'}",
            "Akku: " + ("{} {}".format(*griff.akku) if griff.akku else "keine Meldung"),
            "Unbekannte Nachrichten: " + (", ".join(griff.unbekannt) or "keine")]


def _eigene_ip(netz, ip):
    with netz.udp() as sock:
        try:
            sock.connect((ip, 9))       # sendet nichts, wählt nur die Route
            return sock.getsockname()[0]
        except OSError:
            return "unbekannt"


def bericht(ip=None, interface=None):
    verbindung = kamera._still(wlan.aktive_verbindung) if interface else None
    geraet, schnell, alle, kamera_wlan = kamera.ziele(ip, interface, verbindung)
    netz = protokolle.Netz(geraet)
    ziel = schnell[0]
    zeilen = ["Endoskop-Diagnose", f"System: {platform.system()} {platform.release()}, Python {platform.python_version()}",
              f"WLAN-Gerät: {geraet or 'nicht ermittelt'}",
              f"Sockets am WLAN-Gerät: {'ja' if netz.gebunden else 'nein, normales Routing'}",
              f"Kamera-WLAN erkannt: {'ja' if kamera_wlan else 'nein'}", f"Geprüfte Adresse: {ziel}",
              f"Eigene Adresse: {_eigene_ip(netz, ziel)}"]
    if geraet and not ip:
        zeilen.append(f"Gateway: {kamera._still(wlan.gateway, geraet) or 'nicht ermittelt'}"
                      if kamera_wlan else "Gateway: nicht abgefragt")
    # Das Bild kommt zuerst: Die Portprüfung könnte eine Kamera mit wenigen Verbindungen stören.
    treffer, versucht = kamera.erkennen(netz, schnell, alle, protokolle.FAMILIEN)
    if treffer:
        familie, bilder = treffer
        breite, hoehe = protokolle.jpeg_groesse(bilder[0])
        rate, mittel = _messen(familie, bilder)
        familie.schliessen()
        zeilen += [f"Erkannt: {familie.titel}", f"Bild: {breite}x{hoehe}, {rate:.1f} Bilder/s, im Mittel {mittel} Byte"]
        if isinstance(familie, protokolle.RohTcp):
            print("Bitte jetzt nacheinander die Tasten am Griff drücken (8 Sekunden) …", file=sys.stderr)
            zeilen += griff_bericht(familie.ip, geraet)
    else:
        zeilen.append("Erkannt: keine Familie")
        for familie in versucht:
            zeilen.append(f"  {familie.titel} an {familie.ip}: {familie.fehler or 'kein Bild'}"
                          + (f", Antwort {familie.erste_antwort[:32].hex()}" if familie.erste_antwort else ""))
    if kamera_wlan:
        offen = netz.offene_ports([(ziel, port) for port in TCP_PORTS], 1.5)
        zeilen.append("Offene TCP-Ports: " + (", ".join(str(p) for _, p in sorted(offen)) or "keine"))
        antworten = _udp_antworten(netz, ziel)
        for port, _ in UDP_GRUESSE:
            zeilen.append(f"UDP {port}: " + (antworten[port].hex() if port in antworten else "keine Antwort"))
    else:
        zeilen.append("Weitere Prüfungen übersprungen: Bitte zuerst mit dem Kamera-WLAN verbinden "
                      "oder die Adresse mit --ip angeben.")
    return bereinigen("\n".join(zeilen))


def main():
    parser = argparse.ArgumentParser(prog="endoskop.diagnose", description="Prüft, wie die Kamera antwortet.")
    parser.add_argument("--ip", help="Adresse der Kamera")
    parser.add_argument("--interface", help="WLAN-Gerät")
    argumente = parser.parse_args()
    if argumente.ip:
        try:
            socket.inet_aton(argumente.ip)
        except OSError:
            parser.error("--ip muss eine IPv4-Adresse sein")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    print("Prüfe, das dauert bis zu 30 Sekunden …", file=sys.stderr)
    print(bericht(argumente.ip, argumente.interface))


if __name__ == "__main__":
    main()
