"""Tasten am Griff des Endoskops (Steuerkanal UDP 20000).

REGEL: Gesendet werden darf ausschließlich ANFRAGE, eine reine Informationsabfrage. Benachbarte Befehle
beschreiben den Flash, ändern das WLAN-Passwort oder schalten die Kamera aus. Keine weiteren Befehle
ergänzen und nichts ausprobieren.

Nachrichten beginnen mit "JHCMD". Am Gerät bestätigt ist nur die Antwort auf ANFRAGE (20 00, Modell ab
Byte 24). Aus der Analyse der offiziellen App, noch nicht am Gerät bestätigt: 00 01 Fototaste, 00 02
Videotaste, 10 1x Akkustufe (untere 4 Bit), 10 21 n Akkuwert; die Skala ist jeweils unbekannt.

Die Kamera antwortet immer an unseren Port 20000. Firewalls lassen nur Antworten durch, deshalb hält die
regelmäßige Anfrage vom selben Port den Weg offen.
"""
import re
import threading
import time

from .protokolle import Netz

KENNUNG = b"JHCMD"
ANFRAGE = KENNUNG + b"\x20\x00"
TASTEN = {b"\x00\x01": "foto", b"\x00\x02": "video"}


def deuten(paket):
    """-> ("taste", name) | ("akku", (art, wert)) | ("modell", name) | None für Unbekanntes"""
    if not paket.startswith(KENNUNG) or len(paket) < 7:
        return None
    befehl = bytes(paket[5:7])
    if befehl in TASTEN:
        return "taste", TASTEN[befehl]
    if befehl[0] == 0x10 and befehl[1] >> 4 == 1:
        return "akku", ("stufe", befehl[1] & 0x0F)
    if befehl == b"\x10\x21" and len(paket) > 7:
        return "akku", ("wert", paket[7])
    if befehl == ANFRAGE[5:]:
        modell = re.match(rb"[A-Za-z0-9 ._-]+", paket[24:40])
        if modell:
            return "modell", modell[0].decode().strip()
    return None


class Griff:
    """on_taste("foto" | "video"), on_akku(art, wert) mit art "stufe" (0..15) oder "wert" (0..255) und
    on_modell(name) laufen im eigenen Thread, die beiden letzten nur bei Änderung.
    Erst starten, wenn die Kamera als Roh-JPEG-Familie erkannt ist."""

    KAMERA_PORT = LOKALER_PORT = 20000
    ABSTAND = 10.0          # zwischen zwei Anfragen
    ABSTAND_ANFANG = 2.0    # die ersten Anfragen, solange noch keine Antwort kam
    NEUER_VERSUCH = 5.0     # wenn der Port belegt oder das WLAN weg ist
    RUHE = 0.6              # dieselbe Taste zählt erst nach so langer Pause wieder
    MERKEN = 8              # unbekannte Nachrichten für die Diagnose

    def __init__(self, on_taste, on_akku=None, on_modell=None, ip="192.168.31.1", interface=None):
        self._rueckrufe = {"taste": on_taste, "akku": on_akku, "modell": on_modell}
        self._ip, self._interface = ip, interface
        self._thread, self._stopp = None, threading.Event()
        self.modell = self.akku = None
        self.empfangsbereit = False     # False: Port 20000 belegt oder kein Netz
        self.unbekannt = []             # Hex der ersten verschiedenen unbekannten Nachrichten

    def start(self):
        if self._thread and self._thread.is_alive() and not self._stopp.is_set():
            return
        self._stopp = threading.Event()
        self._thread = threading.Thread(target=self._lauf, args=(self._stopp,), daemon=True, name="Griff")
        self._thread.start()

    def stop(self):
        self._stopp.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(2.5)

    def _lauf(self, stopp):
        while not stopp.is_set():
            try:
                netz = Netz(self._interface, stopp)
                with netz.udp(self.LOKALER_PORT) as sock:
                    self.empfangsbereit = True
                    self._empfangen(netz, sock)
            except OSError:
                pass                    # still bleiben, das Livebild läuft auch ohne Tasten
            except Exception as fehler:
                print(f"Griff: {fehler!r}")
            self.empfangsbereit = False
            stopp.wait(self.NEUER_VERSUCH)

    def _empfangen(self, netz, sock):
        zuletzt, anfragen, naechste, beantwortet = {}, 0, 0.0, False
        while not netz.stopp.is_set():
            jetzt = time.monotonic()
            if jetzt >= naechste:
                sock.sendto(ANFRAGE, (self._ip, self.KAMERA_PORT))      # einzige Sendestelle, siehe REGEL
                anfragen += 1
                naechste = jetzt + (self.ABSTAND_ANFANG if anfragen < 3 and not beantwortet else self.ABSTAND)
            if not netz.warte([sock], min(1.0, max(0.0, naechste - jetzt))):
                continue
            try:
                paket, absender = sock.recvfrom(2048)
            except (BlockingIOError, ConnectionResetError):     # Letzteres: Windows nach ICMP-Antwort
                continue
            if absender[0] != self._ip:
                continue
            beantwortet = True
            self._verarbeiten(paket, zuletzt, netz.stopp)

    def _verarbeiten(self, paket, zuletzt, stopp):
        ergebnis = deuten(paket)
        if ergebnis is None:
            text = paket[:32].hex()
            if text and text not in self.unbekannt and len(self.unbekannt) < self.MERKEN:
                self.unbekannt.append(text)
            return
        art, wert = ergebnis
        if art == "taste":
            # Gehalten wiederholt sich die Nachricht; jede Wiederholung verlängert die Ruhezeit.
            jetzt = time.monotonic()
            vorher, zuletzt[wert] = zuletzt.get(wert), jetzt
            if vorher is not None and jetzt - vorher < self.RUHE:
                return
            werte = (wert,)
        else:
            if getattr(self, art) == wert:
                return
            setattr(self, art, wert)
            werte = wert if art == "akku" else (wert,)
        rueckruf = self._rueckrufe[art]
        if rueckruf and not stopp.is_set():
            try:
                rueckruf(*werte)
            except Exception as fehler:
                print(f"Fehler in der Oberfläche: {fehler!r}")
