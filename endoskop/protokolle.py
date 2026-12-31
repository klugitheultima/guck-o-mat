"""Kamerafamilien: Parser/Assembler (ohne Sockets) und die Verbindungen dazu.

Das KS Tools 550.7560 sendet nach dem Verbinden auf TCP 8080 sofort JPEG an JPEG (selbst gemessen).
Die übrigen Familien sind nur gegen Simulatoren getestet. Verwendet wurden ausschließlich
Protokollfakten, kein fremder Code. Quellen, mit Dank:

- inskam TCP 80: Proof of Concept "inskam-ypc99" für das YPC99-Endoskop
- Schnappschuss-Port 36299: ypc-wifi-endoscope-mac-viewer
- Wifiview UDP 8031/8032: Endoscope-Hacking (iTiMO) und rbeilvert/otoscope
- BoundaryS TCP 7060: n8henrie, mplough, mkarr/boroscope_stream_fixer
- Übersicht der Familien: The-Dorkknight/earscope-app
"""
import errno
import select
import socket
import struct
import threading
import time

MAX_JPEG = 6 * 1024 * 1024
SOI, EOI = b"\xff\xd8", b"\xff\xd9"

# Von den Tests überschreibbar.
PORTS = {
    "roh": 8080,
    "inskam": 80,
    "schnappschuss": 36299,
    "wifiview": (8032, 8031),
    "boundary": 7060,
    "http": (8080, 81, 80, 8081, 8192),
}


# --- JPEG ---------------------------------------------------------------------

def _aufbau(daten):
    """(breite, höhe, beginn_scan); None: noch unvollständig; ValueError: kein gültiges JPEG."""
    groesse, i = None, 2
    while True:
        if i + 4 > len(daten):
            return None
        if daten[i] != 0xFF:
            raise ValueError("JPEG-Marker fehlt")
        marker = daten[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker in (0x00, 0xD8, 0xD9):
            raise ValueError("unerwarteter JPEG-Marker")
        laenge = struct.unpack_from(">H", daten, i + 2)[0]
        if laenge < 2:
            raise ValueError("ungültige Segmentlänge")
        if marker in (0xC0, 0xC1, 0xC2):
            if i + 9 > len(daten):
                return None
            hoehe, breite = struct.unpack_from(">HH", daten, i + 5)
            if not (16 <= breite <= 8192 and 16 <= hoehe <= 8192):
                raise ValueError("unplausible Bildgröße")
            groesse = (breite, hoehe)
        if marker == 0xDA:
            if groesse is None:
                raise ValueError("Bildgröße fehlt")
            return (*groesse, i + 2 + laenge)
        i += 2 + laenge


def jpeg_groesse(jpeg):
    """(breite, höhe) oder None."""
    try:
        aufbau = _aufbau(jpeg) if jpeg[:2] == SOI else None
    except ValueError:
        return None
    return aufbau[:2] if aufbau else None


def jpeg_pruefen(daten):
    """Prüft das JPEG und schneidet Füllbytes am Ende ab; None, wenn ungültig."""
    if len(daten) > MAX_JPEG or daten[:2] != SOI:
        return None
    try:
        aufbau = _aufbau(daten)
    except ValueError:
        return None
    ende = daten.find(EOI, aufbau[2]) if aufbau else -1
    return bytes(daten[:ende + 2]) if ende >= 0 else None


class JpegStrom:
    """Schneidet vollständige JPEGs aus einem Bytestrom, egal was dazwischen steht."""

    def __init__(self):
        self.puffer = bytearray()
        self._ab = 0

    def _weg(self, anzahl):
        del self.puffer[:anzahl]
        self._ab = 0

    def fuettern(self, daten):
        puffer, fertig = self.puffer, []
        puffer += daten
        while True:
            anfang = puffer.find(SOI + b"\xff")
            if anfang < 0:
                self._weg(max(0, len(puffer) - 2))
                break
            if anfang:
                self._weg(anfang)
            try:
                aufbau = _aufbau(puffer)
            except ValueError:
                self._weg(2)
                continue
            if aufbau is None:
                break
            suche = max(aufbau[2], self._ab)
            ende = puffer.find(EOI, suche)
            neu = puffer.find(SOI + b"\xff", suche, ende if ende >= 0 else len(puffer))
            if neu >= 0:            # Bild brach mittendrin ab, das nächste hat schon begonnen
                self._weg(neu)
                continue
            if ende < 0:
                self._ab = max(aufbau[2], len(puffer) - 2)
                break
            fertig.append(bytes(puffer[:ende + 2]))
            self._weg(ende + 2)
        if len(puffer) > MAX_JPEG:
            self._weg(len(puffer))
        return fertig


# --- inskam TCP 80 --------------------------------------------------------------

INSKAM_KOPF = b"\x05\x33\x8b\x11"
INSKAM_BILD, INSKAM_START = 0x25, 0x0E


def inskam_nachricht(befehl, nutzlast=b""):
    return INSKAM_KOPF + struct.pack("<BBHH", befehl, 0, len(nutzlast), 0) + nutzlast


INSKAM_ANMELDUNG = (
    inskam_nachricht(0x00)
    + inskam_nachricht(0x02, bytes.fromhex("06ba4988d521ea126401dcf4bb5d486d93bc"))
    + inskam_nachricht(0x2F, b"\0") + inskam_nachricht(0x05)
    + inskam_nachricht(INSKAM_START, bytes(4)))


class InskamParser:
    """Nachrichten: Kennung, Befehl, 0, Länge u16, 0 0, Nutzlast. Bildstücke beginnen mit einem
    Zusatzbyte, das erste Stück eines Bildes hat davor noch 17 Byte Bildkopf."""

    def __init__(self):
        self.puffer, self.bild = bytearray(), None

    def _abschluss(self):
        jpeg = jpeg_pruefen(self.bild) if self.bild else None
        self.bild = None
        return [jpeg] if jpeg else []

    def fuettern(self, daten):
        self.puffer += daten
        puffer, fertig = self.puffer, []
        while True:
            anfang = puffer.find(INSKAM_KOPF)
            if anfang < 0:
                if len(puffer) > 3:
                    self.bild = None
                    del puffer[:-3]
                break
            if anfang:
                self.bild = None        # Gleichlauf verloren
                del puffer[:anfang]
            if len(puffer) < 10:
                break
            befehl, _, laenge = struct.unpack_from("<BBH", puffer, 4)
            if len(puffer) < 10 + laenge:
                break
            nutzlast = bytes(puffer[10:10 + laenge])
            del puffer[:10 + laenge]
            if befehl != INSKAM_BILD:
                continue
            start = nutzlast.find(SOI + b"\xff", 0, 64)
            if start >= 0:
                fertig += self._abschluss()
                self.bild = bytearray(nutzlast[start:])
            elif self.bild is not None:
                self.bild += nutzlast[1:]
                if len(self.bild) > MAX_JPEG:
                    self.bild = None
            if self.bild is not None and nutzlast.rstrip(b"\0").endswith(EOI):
                fertig += self._abschluss()
        return fertig


# --- Wifiview UDP -----------------------------------------------------------------

WIFIVIEW_START = b"\x99\x99\x01\x00" + bytes(20)


class WifiviewSammler:
    """24-Byte-Kopf: 0x66, Art, 2 Byte (Zähler oder Format), Gesamtgröße u32, 4 Byte, Stück ab 0 u16,
    Stücklänge u16, Lage u32, 4 Byte. Bis zu drei Bilder dürfen gleichzeitig offen sein."""

    OFFEN = 3

    def __init__(self):
        self.bilder = {}

    def fuettern(self, paket):
        if len(paket) <= 24 or paket[0] != 0x66:
            return []
        gesamt, = struct.unpack_from("<I", paket, 4)
        nummer, laenge = struct.unpack_from("<HH", paket, 12)
        daten = bytes(paket[24:24 + laenge])
        if not 0 < gesamt <= MAX_JPEG or not laenge or len(daten) != laenge:
            return []
        schluessel = (paket[2:4], gesamt)
        teile = self.bilder.setdefault(schluessel, {})
        # Bei Kameras ohne Bildzähler zeigt nur die Wiederholung einer Nummer das nächste Bild an.
        if nummer in teile and (nummer == 0 or teile[nummer] != daten):
            teile.clear()
        teile[nummer] = daten
        while len(self.bilder) > self.OFFEN:
            del self.bilder[next(iter(self.bilder))]
        summe = sum(map(len, teile.values()))
        if summe > gesamt:
            del self.bilder[schluessel]
        if summe != gesamt or max(teile) != len(teile) - 1:
            return []
        del self.bilder[schluessel]
        jpeg = jpeg_pruefen(b"".join(teile[n] for n in range(len(teile))))
        return [jpeg] if jpeg else []


# --- BoundaryS TCP 7060 -------------------------------------------------------------

class BoundaryParser:
    """'BoundaryS', 32 Byte Kopf (JPEG-Größe u32 an Stelle 13), JPEG, 'BoundaryE'.
    Die Kamera invertiert das mittlere Byte jedes Bildes."""

    ANFANG, ENDE, KOPF = b"BoundaryS", b"BoundaryE", 41

    def __init__(self):
        self.puffer = bytearray()

    def fuettern(self, daten):
        self.puffer += daten
        puffer, fertig = self.puffer, []
        while True:
            anfang = puffer.find(self.ANFANG)
            if anfang < 0:
                del puffer[:max(0, len(puffer) - len(self.ANFANG) + 1)]
                break
            del puffer[:anfang]
            if len(puffer) < self.KOPF:
                break
            groesse, = struct.unpack_from("<I", puffer, 13)
            ende = self.KOPF + groesse
            if not 100 <= groesse <= MAX_JPEG:
                del puffer[:len(self.ANFANG)]
                continue
            if len(puffer) < ende + len(self.ENDE):
                break
            if puffer[ende:ende + len(self.ENDE)] != self.ENDE:
                del puffer[:len(self.ANFANG)]
                continue
            bild = puffer[self.KOPF:ende]
            bild[groesse // 2] ^= 0xFF
            del puffer[:ende + len(self.ENDE)]
            jpeg = jpeg_pruefen(bild)
            if jpeg:
                fertig.append(jpeg)
        return fertig


# --- Sockets ----------------------------------------------------------------------------

class ProtokollFehler(OSError):
    """Die Gegenstelle spricht etwas anderes oder hat die Verbindung beendet."""


class Netz:
    """Erzeugt Sockets, möglichst fest am WLAN-Interface, und wartet unterbrechbar."""

    def __init__(self, interface=None, stopp=None):
        self.stopp = stopp or threading.Event()
        self.interface = interface
        self.gebunden = False
        if interface and hasattr(socket, "SO_BINDTODEVICE"):
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                self.gebunden = self._binden(probe)

    def _binden(self, sock):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.interface.encode() + b"\0")
            return True
        except OSError:
            return False

    def _socket(self, art):
        sock = socket.socket(socket.AF_INET, art)
        sock.setblocking(False)
        if self.gebunden and not self._binden(sock):
            sock.close()
            raise ProtokollFehler("Das WLAN-Gerät ist nicht mehr verfügbar.")
        return sock

    def udp(self, port=0):
        sock = self._socket(socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            sock.bind(("", port))
        except OSError:
            sock.close()
            raise
        return sock

    def warte(self, lesen, frist, schreiben=()):
        """Bereite Sockets; leere Liste nach Ablauf der Frist oder bei stop()."""
        ende = time.monotonic() + frist
        while not self.stopp.is_set():
            rest = max(0.0, min(0.1, ende - time.monotonic()))
            if lesen or schreiben:
                # Windows meldet fehlgeschlagene Verbindungen nur in der dritten Liste.
                bereit = select.select(list(lesen), list(schreiben), list(schreiben), rest)
                if any(bereit):
                    return list(dict.fromkeys(bereit[0] + bereit[1] + bereit[2]))
            else:
                self.stopp.wait(rest)
            if time.monotonic() >= ende:
                break
        return []

    def offene_ports(self, ziele, frist=0.8):
        """Welche (ip, port) nehmen TCP-Verbindungen an? Alle werden gleichzeitig versucht."""
        socks, offen = {}, set()
        ende = time.monotonic() + frist
        try:
            for ziel in dict.fromkeys(ziele):
                sock = self._socket(socket.SOCK_STREAM)
                socks[sock] = ziel
                sock.connect_ex(ziel)
            wartend = set(socks)
            while wartend and time.monotonic() < ende and not self.stopp.is_set():
                for sock in self.warte((), ende - time.monotonic(), wartend):
                    wartend.discard(sock)
                    if self._steht(sock):
                        offen.add(socks[sock])
        except OSError:
            pass
        finally:
            for sock in socks:
                sock.close()
        return offen

    @staticmethod
    def _steht(sock):
        if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
            return False
        try:
            sock.getpeername()
            return True
        except OSError:
            return False

    def tcp(self, ip, port, frist=1.0):
        sock = self._socket(socket.SOCK_STREAM)
        try:
            fehler = sock.connect_ex((ip, port))
            if fehler not in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, getattr(errno, "WSAEWOULDBLOCK", 0)):
                raise ProtokollFehler(f"TCP {port} nicht erreichbar")
            if not self.warte((), frist, [sock]) or not self._steht(sock):
                raise ProtokollFehler(f"TCP {port} nicht erreichbar")
            return sock
        except BaseException:
            sock.close()
            raise

    def lies(self, sock, frist):
        if not self.warte([sock], frist):
            raise ProtokollFehler("Zeitüberschreitung")
        daten = sock.recv(65536)
        if not daten:
            raise ProtokollFehler("Die Kamera hat die Verbindung beendet.")
        return daten


class Familie:
    name = titel = ""
    probezeit = 2.0
    tcp = True

    def __init__(self, netz, ip):
        self.netz, self.ip = netz, ip
        self.sockel, self.vorrat = [], []
        self.erste_antwort = b""
        self.fehler = ""

    @classmethod
    def ports(cls):
        wert = PORTS[cls.name]
        return wert if isinstance(wert, tuple) else (wert,)

    def _merken(self, daten):
        if not self.erste_antwort:
            self.erste_antwort = bytes(daten[:64])

    def oeffnen(self):
        self.sockel = [self.netz.tcp(self.ip, self.ports()[0])]

    def takt(self, jetzt):
        """Lebenszeichen an die Kamera."""

    def paket(self, daten):
        """Empfangene Bytes -> Liste vollständiger JPEGs."""
        return self.parser.fuettern(daten)

    def bilder(self, wartezeit):
        """Wartet höchstens wartezeit Sekunden; OSError, wenn die Verbindung weg ist."""
        fertig, self.vorrat = self.vorrat, []
        self.takt(time.monotonic())
        for sock in self.netz.warte(self.sockel, 0 if fertig else wartezeit):
            for _ in range(256):
                try:
                    daten, absender = sock.recvfrom(65536)
                except (BlockingIOError, InterruptedError):
                    break
                except ConnectionResetError:
                    if self.tcp:
                        raise
                    continue        # Windows: ICMP-Antwort auf ein früheres UDP-Paket
                if self.tcp and not daten:
                    if fertig:
                        break
                    raise ProtokollFehler("Die Kamera hat die Verbindung beendet.")
                if not self.tcp and absender[0] != self.ip:
                    continue
                self._merken(daten)
                fertig += self.paket(daten)
                if self.tcp and fertig:
                    break
        return fertig

    def schliessen(self):
        for sock in self.sockel:
            sock.close()
        self.sockel = []


class RohTcp(Familie):
    """Verbinden, nichts senden: Es kommt JPEG an JPEG ohne Trennzeichen."""
    name, titel = "roh", "Roh-JPEG über TCP 8080"
    probezeit = 1.5

    def oeffnen(self):
        self.parser = JpegStrom()
        super().oeffnen()


class Inskam(Familie):
    name, titel = "inskam", "inskam TCP 80"

    def oeffnen(self):
        self.parser = InskamParser()
        super().oeffnen()
        self.sockel[0].sendall(INSKAM_ANMELDUNG)

    def paket(self, daten):
        if self.erste_antwort.startswith((b"HTTP/", b"<")):
            raise ProtokollFehler("normaler Webserver, keine inskam-Kamera")
        return super().paket(daten)


class Boundary(Familie):
    name, titel = "boundary", "BoundaryS TCP 7060"

    def oeffnen(self):
        self.parser = BoundaryParser()
        super().oeffnen()


class Wifiview(Familie):
    name, titel = "wifiview", "Wifiview UDP 8031/8032"
    tcp = False

    def oeffnen(self):
        self.parser = WifiviewSammler()
        self.sockel = [self.netz.udp()]
        for _ in range(11):         # manche Kameras überhören die ersten Pakete
            self._gruss()
        self._naechster = time.monotonic() + 0.5

    def _gruss(self):
        for port in self.ports():
            try:
                self.sockel[0].sendto(WIFIVIEW_START, (self.ip, port))
            except OSError:
                pass

    def takt(self, jetzt):
        if jetzt >= self._naechster:
            self._gruss()
            self._naechster = jetzt + 0.5


class Http(Familie):
    """MJPEG-Strom oder Einzelbilder, die nacheinander abgeholt werden."""
    name, titel = "http", "MJPEG über HTTP"
    suchzeit = 6.0
    PFADE = ("/?action=stream", "/stream", "/video", "/mjpeg", "/", "/capture", "/snapshot.jpg",
             "/shot.jpg", "/?action=snapshot")

    def _holen(self, port, pfad, frist=1.5):
        """(sock, Status, Content-Type, schon gelesener Inhalt)"""
        sock = self.netz.tcp(self.ip, port)
        ende = time.monotonic() + frist
        try:
            sock.sendall(f"GET {pfad} HTTP/1.0\r\nHost: {self.ip}\r\nConnection: close\r\n\r\n".encode())
            daten = b""
            while b"\r\n\r\n" not in daten:
                daten += self.netz.lies(sock, max(0, ende - time.monotonic()))
                self._merken(daten)
                if not daten.startswith(b"HTTP/"[:len(daten)]) or len(daten) > 1 << 17:
                    raise ProtokollFehler("keine HTTP-Antwort")
            kopf, _, inhalt = daten.partition(b"\r\n\r\n")
            zeilen = kopf.decode("latin-1").split("\r\n")
            teile = zeilen[0].split()
            if len(teile) < 2 or not teile[1].isdigit():
                raise ProtokollFehler("ungültige HTTP-Antwort")
            art = next((z.split(":", 1)[1].strip().lower() for z in zeilen[1:]
                        if z.lower().startswith("content-type:")), "")
            return sock, int(teile[1]), art, inhalt
        except BaseException:
            sock.close()
            raise

    def _einzelbild(self, sock, inhalt, frist=2.0):
        strom, ende = JpegStrom(), time.monotonic() + frist
        while True:
            fertig = strom.fuettern(inhalt)
            if fertig:
                return fertig[0]
            inhalt = self.netz.lies(sock, max(0, ende - time.monotonic()))

    def oeffnen(self):
        ende = time.monotonic() + self.suchzeit
        self.einzel = None
        for port in self.ports():
            for pfad in self.PFADE:
                if self.netz.stopp.is_set() or time.monotonic() > ende:
                    raise ProtokollFehler("kein Bild über HTTP gefunden")
                try:
                    sock, status, art, inhalt = self._holen(port, pfad)
                except OSError:
                    break           # Port zu oder kein HTTP
                if status == 401:
                    self.fehler = "Die Kamera verlangt eine Anmeldung."
                try:
                    if status == 200 and "multipart" in art:
                        self.parser = JpegStrom()
                        self.vorrat = self.parser.fuettern(inhalt)
                        self.sockel = [sock]
                        return
                    if status == 200 and ("image/" in art or inhalt.startswith(SOI)):
                        self.vorrat = [self._einzelbild(sock, inhalt)]
                        self.einzel = (port, pfad)
                        self._pause, self._naechstes = 0.0, time.monotonic() + 0.07
                        return
                except OSError:
                    pass
                finally:
                    if not self.sockel:
                        sock.close()
        raise ProtokollFehler(self.fehler or "kein Bild über HTTP gefunden")

    def bilder(self, wartezeit):
        if not self.einzel:
            return super().bilder(wartezeit)
        if self.vorrat:
            fertig, self.vorrat = self.vorrat, []
            return fertig
        rest = self._naechstes - time.monotonic()
        if rest > 0:
            self.netz.warte((), min(rest, wartezeit))
            if rest > wartezeit:
                return []
        # Nie zwei Anfragen gleichzeitig: Manche Firmware hängt sich sonst auf.
        beginn, sock = time.monotonic(), None
        try:
            sock, status, _, inhalt = self._holen(*self.einzel)
            if status != 200:
                raise ProtokollFehler(f"HTTP {status}")
            bild = self._einzelbild(sock, inhalt)
        except OSError:
            self._pause = min(1.0, self._pause * 2 or 0.2)
            self._naechstes = time.monotonic() + self._pause
            return []
        finally:
            if sock:
                sock.close()
        self._pause, self._naechstes = 0.0, beginn + 0.07
        return [bild]


class Schnappschuss(Http):
    name, titel = "schnappschuss", "Einzelbilder über HTTP 36299"
    PFADE = ("/snapshot.cgi?user=admin&pwd=",)


# Reihenfolge = Wahrscheinlichkeit
FAMILIEN = (RohTcp, Inskam, Schnappschuss, Wifiview, Boundary, Http)
