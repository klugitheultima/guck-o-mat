"""Kamera-Thread: Erkennung, Bildempfang und Wiederverbindung."""
import io
import math
import threading
import time

from . import protokolle, wlan
from .protokolle import FAMILIEN, Netz, RohTcp, jpeg_groesse

KAMERA_IP = "192.168.31.1"
BEKANNTE_ADRESSEN = ("192.168.1.1", "192.168.10.123", "192.168.0.10")
ABRISS = 3.0        # Sekunden ohne Bild
PAUSE = 1.0         # zwischen zwei Suchläufen


def erreichbar(ip=KAMERA_IP, port=8080, timeout=1.0, interface=None):
    """True, wenn dort wirklich ein JPEG-Strom ankommt; ein offener Port allein genügt nicht."""
    ende = time.monotonic() + timeout
    sock = None
    try:
        netz = Netz(interface)
        sock = netz.tcp(ip, port, timeout)
        strom = protokolle.JpegStrom()
        while time.monotonic() < ende:
            if strom.fuettern(netz.lies(sock, max(0, ende - time.monotonic()))):
                return True
    except (OSError, ValueError):
        pass
    finally:
        if sock:
            sock.close()
    return False


def probieren(netz, familien):
    """Öffnet die Familien und liefert (familie, bilder) der ersten mit gültigem JPEG, sonst None."""
    offen, sieger = [], None
    try:
        for familie in familien:
            try:
                familie.oeffnen()
                offen.append(familie)
            except OSError as fehler:
                familie.fehler = str(fehler)
                familie.schliessen()
        ende = time.monotonic() + max((f.probezeit for f in offen), default=0)
        while offen and time.monotonic() < ende and not netz.stopp.is_set():
            for familie in list(offen):
                try:
                    bilder = familie.bilder(0.05)
                except OSError as fehler:
                    familie.fehler = str(fehler)
                    familie.schliessen()
                    offen.remove(familie)
                    continue
                if bilder:
                    sieger = familie
                    return familie, bilder
        return None
    finally:
        for familie in offen:
            if familie is not sieger:
                familie.schliessen()


def erkennen(netz, schnell, adressen, klassen, melden=lambda text: None):
    """-> ((familie, bilder) oder None, alle versuchten Familien)"""
    versucht = []

    def versuch(familien):
        versucht.extend(familien)
        return probieren(netz, familien)

    if RohTcp in klassen:
        for ip in schnell:
            treffer = versuch([RohTcp(netz, ip)])
            if treffer or netz.stopp.is_set():
                return treffer, versucht
    rest = [k for k in klassen if k is not RohTcp]
    if not rest or not adressen:
        return None, versucht
    offen = netz.offene_ports([(ip, port) for k in klassen if k.tcp for ip in adressen for port in k.ports()])
    for klasse in klassen:
        if klasse.tcp:
            ziele = [ip for ip in adressen if any((ip, port) in offen for port in klasse.ports())
                     and not (klasse is RohTcp and ip in schnell)]
            gruppen = [[klasse(netz, ip)] for ip in ziele]
        else:
            gruppen = [[klasse(netz, ip) for ip in adressen]]
        for gruppe in gruppen:
            if netz.stopp.is_set():
                return None, versucht
            melden(f"Prüfe {klasse.titel} …")
            treffer = versuch(gruppe)
            if treffer:
                return treffer, versucht
    return None, versucht


def ziele(ip, interface, verbindung=None):
    """-> (interface, schnelle Adressen, alle Adressen, ist Kamera-WLAN)

    Ohne bestätigtes Kamera-WLAN wird nur 192.168.31.1:8080 versucht, damit nichts Fremdes im
    Heimnetz angesprochen wird. verbindung: Kennung des WLANs, das der Aufrufer gewählt hat."""
    if ip:
        if interface is None and not ip.startswith("127."):
            interface = _still(wlan.interface)
        return interface, [ip], [ip], True
    gewaehlt = interface is not None
    interface = interface or _still(wlan.interface)
    if not interface:
        return None, [KAMERA_IP], [], False
    kamera_wlan = wlan.ist_kamera_ssid(_still(wlan.aktive_ssid) or "")
    if not kamera_wlan and gewaehlt and verbindung:
        kamera_wlan = _still(wlan.aktive_verbindung) == verbindung
    if not kamera_wlan:
        return interface, [KAMERA_IP], [], False
    gateway = _still(wlan.gateway, interface)
    schnell = list(dict.fromkeys(a for a in (gateway, KAMERA_IP) if a))
    return interface, schnell, schnell, True


def _still(funktion, *argumente):
    try:
        return funktion(*argumente)
    except wlan.WlanFehler:
        return None


class _Hintergrund:
    def __init__(self, on_frame, on_status, ip=None, protokoll=None, interface=None):
        self.on_frame, self.on_status = on_frame, on_status
        self.ip, self.protokoll, self.interface = ip, protokoll, interface
        self._thread, self._stopp = None, threading.Event()
        self._sperre = threading.Lock()

    def start(self):
        with self._sperre:
            if self._thread and self._thread.is_alive() and not self._stopp.is_set():
                return
            self._stopp = threading.Event()
            self._thread = threading.Thread(target=self._sicher, args=(self._stopp,), daemon=True,
                                            name=type(self).__name__)
            self._thread.start()

    def stop(self):
        with self._sperre:
            self._stopp.set()
            thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(2.5)

    def _sicher(self, stopp):
        letzter = [None]

        def status(zustand, text):
            if not stopp.is_set() and letzter[0] != (zustand, text):
                letzter[0] = (zustand, text)
                self._rufen(self.on_status, zustand, text)

        def bild(jpeg):
            if not stopp.is_set():
                self._rufen(self.on_frame, jpeg, time.monotonic())

        while not stopp.is_set():
            try:
                self._lauf(stopp, status, bild)
            except Exception as fehler:     # der Thread darf nie sterben
                status("fehler", f"Unerwarteter Fehler: {fehler}. Neuer Versuch …")
                stopp.wait(PAUSE)

    @staticmethod
    def _rufen(funktion, *argumente):
        try:
            funktion(*argumente)
        except Exception as fehler:
            print(f"Fehler in der Oberfläche: {fehler!r}")


class Kamera(_Hintergrund):
    """Schnittstelle siehe docs/ARCHITEKTUR.md. protokoll: Name aus protokolle.FAMILIEN oder None."""

    def __init__(self, on_frame, on_status, ip=None, protokoll=None, interface=None):
        super().__init__(on_frame, on_status, ip, protokoll, interface)
        self._klassen = tuple(k for k in FAMILIEN if protokoll in (None, "auto", k.name))
        if not self._klassen:
            raise ValueError(f"Unbekanntes Protokoll: {protokoll}")

    def _lauf(self, stopp, status, bild):
        verbindung = _still(wlan.aktive_verbindung) if self.interface and not self.ip else None
        zuletzt = None
        while not stopp.is_set():
            if zuletzt is None:
                status("suche", "Suche Kamera …")
            interface, schnell, alle, kamera_wlan = ziele(self.ip, self.interface, verbindung)
            netz = Netz(interface, stopp)
            if netz.gebunden and kamera_wlan and not self.ip:
                alle = list(dict.fromkeys([*alle, *BEKANNTE_ADRESSEN]))
            treffer = None
            if zuletzt and zuletzt[1] in (schnell if zuletzt[0] is RohTcp else alle):
                treffer = probieren(netz, [zuletzt[0](netz, zuletzt[1])])   # nach Abriss zuerst dasselbe
            if not treffer:
                treffer, versucht = erkennen(netz, schnell, alle, self._klassen,
                                             lambda text: status("suche", text) if zuletzt is None else None)
            if not treffer:
                if zuletzt is None:
                    status("suche", self._hinweis(versucht, kamera_wlan))
                stopp.wait(PAUSE)
                continue
            familie, bilder = treffer
            zuletzt = (type(familie), familie.ip)
            try:
                breite, hoehe = jpeg_groesse(bilder[0])
                status("verbunden", f"Verbunden: {familie.titel}, {breite}x{hoehe}")
                grund = self._empfangen(familie, bilder, stopp, bild)
            finally:
                familie.schliessen()
            status("getrennt", f"{grund} Verbinde neu …")
            stopp.wait(0.3)

    @staticmethod
    def _hinweis(versucht, kamera_wlan):
        antwortend = [f for f in versucht if f.erste_antwort]
        if antwortend:
            return f"Gegenstelle antwortet ({antwortend[0].titel}), liefert aber kein Bild. Suche weiter …"
        if not kamera_wlan:
            return "Keine Kamera gefunden. Ist sie eingeschaltet und das Kamera-WLAN verbunden? Suche weiter …"
        return ("Kamera-WLAN verbunden, aber kein Bild. Greift schon ein anderes Gerät oder Programm darauf zu? "
                "Suche weiter …")

    @staticmethod
    def _empfangen(familie, bilder, stopp, bild):
        letztes = time.monotonic()
        while not stopp.is_set():
            for jpeg in bilder:
                letztes = time.monotonic()
                bild(jpeg)
            if time.monotonic() - letztes > ABRISS:
                return "Kein Bild mehr von der Kamera."
            try:
                bilder = familie.bilder(0.2)
            except OSError:
                return "Verbindung zur Kamera unterbrochen."
        return ""


class Testkamera(_Hintergrund):
    """Bewegtes Testbild ohne Kamera."""

    def _lauf(self, stopp, status, bild):
        from PIL import Image, ImageDraw
        status("verbunden", "Testbild, 640x480")
        nummer = 0
        while not stopp.is_set():
            beginn = time.monotonic()
            flaeche = Image.new("RGB", (640, 480), (40, 44, 52))
            stift = ImageDraw.Draw(flaeche)
            for x in range(0, 640, 80):
                stift.rectangle((x, 400, x + 79, 479), fill=(x * 255 // 640, 160, 255 - x * 255 // 640))
            winkel = nummer / 15
            x, y = 320 + 180 * math.cos(winkel), 200 + 120 * math.sin(winkel)
            stift.ellipse((x - 40, y - 40, x + 40, y + 40), fill=(240, 160, 40))
            stift.text((20, 20), f"Testbild {nummer}", fill="white")
            puffer = io.BytesIO()
            flaeche.save(puffer, "JPEG", quality=85)
            bild(puffer.getvalue())
            nummer += 1
            stopp.wait(max(0, 1 / 15 - (time.monotonic() - beginn)))
