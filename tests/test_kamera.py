import socket
import threading
import time
import unittest
from unittest import mock

from endoskop import diagnose, kamera, protokolle as p, wlan
from test_protokolle import BILDER, boundary_paket, inskam_paket, wifiview_pakete


class TcpKamera:
    """Simulierte Kamera auf 127.0.0.1; bedienen(verbindung, nummer) läuft je Verbindung."""

    def __init__(self, bedienen, port=0):
        self.bedienen, self.anzahl, self.laeuft = bedienen, 0, True
        self.server = socket.create_server(("127.0.0.1", port))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._annehmen, daemon=True).start()

    def _annehmen(self):
        while self.laeuft:
            try:
                verbindung, _ = self.server.accept()
            except OSError:
                return
            self.anzahl += 1
            threading.Thread(target=self._bedienen, args=(verbindung, self.anzahl), daemon=True).start()

    def _bedienen(self, verbindung, nummer):
        with verbindung:
            try:
                self.bedienen(verbindung, nummer)
            except OSError:
                pass

    def ende(self):
        self.laeuft = False
        self.server.close()


def senden(verbindung, verpacken=bytes, anzahl=10 ** 6):
    for n in range(anzahl):
        verbindung.sendall(verpacken(BILDER[n % 4]))
        time.sleep(0.02)


def http(verbindung, art, pfad):
    anfrage = verbindung.recv(4096).decode()
    if not anfrage:
        return
    if anfrage.split()[1] != pfad:
        verbindung.sendall(b"HTTP/1.0 404 Not Found\r\nContent-Type: text/html\r\n\r\n<html>")
    elif art == "strom":
        verbindung.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=x\r\n\r\n")
        senden(verbindung, lambda j: b"--x\r\nContent-Type: image/jpeg\r\n\r\n" + j + b"\r\n")
    else:
        verbindung.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: image/jpeg\r\n\r\n" + BILDER[0])


def freier_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Fall(unittest.TestCase):
    def setUp(self):
        zu = freier_port()
        self.ports = {"roh": zu, "inskam": zu, "schnappschuss": zu, "boundary": zu,
                      "wifiview": (zu,), "http": (zu,)}
        flicken = mock.patch.dict(p.PORTS, self.ports)
        flicken.start()
        self.addCleanup(flicken.stop)
        self.bilder, self.status = [], []

    def simulator(self, familie, bedienen, port=0):
        sim = TcpKamera(bedienen, port)
        self.addCleanup(sim.ende)
        p.PORTS[familie] = (sim.port,)
        return sim

    def kamera(self, **argumente):
        argumente.setdefault("ip", "127.0.0.1")
        k = kamera.Kamera(lambda j, t: self.bilder.append(j), lambda z, t: self.status.append((z, t)), **argumente)
        self.addCleanup(k.stop)
        k.start()
        return k

    def warte(self, bedingung, frist=12):
        ende = time.monotonic() + frist
        while not bedingung():
            self.assertLess(time.monotonic(), ende, f"Zeit abgelaufen: {self.status}")
            time.sleep(0.01)

    def erkannt(self, titel):
        self.warte(lambda: len(self.bilder) >= 5)
        self.assertTrue(all(b in BILDER for b in self.bilder))
        self.assertIn(titel, next(t for z, t in self.status if z == "verbunden"))


class Erkennung(Fall):
    def test_roh_schnell_und_ohne_etwas_zu_senden(self):
        empfangen = []

        def bedienen(verbindung, nummer):
            verbindung.settimeout(0.3)
            try:
                empfangen.append(verbindung.recv(10))
            except TimeoutError:
                pass
            verbindung.settimeout(5)
            senden(verbindung)
        self.simulator("roh", bedienen)
        beginn = time.monotonic()
        self.kamera()
        self.erkannt("Roh-JPEG")
        self.assertLess(time.monotonic() - beginn, 1.5)
        self.assertEqual(empfangen, [])

    def test_inskam(self):
        def bedienen(verbindung, nummer):
            daten = b""
            while p.inskam_nachricht(p.INSKAM_START, bytes(4)) not in daten:
                daten += verbindung.recv(1000)
            senden(verbindung, inskam_paket)
        self.simulator("inskam", bedienen)
        self.kamera()
        self.erkannt("inskam")

    def test_boundary(self):
        self.simulator("boundary", lambda v, n: senden(v, boundary_paket))
        self.kamera()
        self.erkannt("BoundaryS")

    def test_http_strom(self):
        self.simulator("http", lambda v, n: http(v, "strom", "/stream"))
        self.kamera()
        self.erkannt("MJPEG")

    def test_schnappschuss(self):
        self.simulator("schnappschuss", lambda v, n: http(v, "bild", "/snapshot.cgi?user=admin&pwd="))
        self.kamera()
        self.erkannt("Einzelbilder")

    def test_wifiview_mit_verlust(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(5)
        self.addCleanup(sock.close)
        p.PORTS["wifiview"] = (sock.getsockname()[1],)

        def senden_udp():
            try:
                while True:
                    daten, ziel = sock.recvfrom(100)
                    if daten == p.WIFIVIEW_START:
                        break
                for n in range(500):
                    pakete = wifiview_pakete(BILDER[n % 4], n)
                    if n % 3 == 0:
                        del pakete[1]
                    for paket in reversed(pakete):
                        sock.sendto(paket, ziel)
                    time.sleep(0.02)
            except OSError:
                pass
        threading.Thread(target=senden_udp, daemon=True).start()
        self.kamera()
        self.erkannt("Wifiview")

    def test_antwort_ohne_bild_geht_zur_naechsten_familie(self):
        self.simulator("roh", lambda v, n: [v.sendall(b"Hallo" * 100), time.sleep(5)])
        self.simulator("inskam", lambda v, n: v.sendall(b"HTTP/1.0 400 Bad Request\r\n\r\n"))
        self.simulator("boundary", lambda v, n: senden(v, boundary_paket))
        self.kamera()
        self.erkannt("BoundaryS")

    def test_unbekanntes_protokoll(self):
        with self.assertRaises(ValueError):
            kamera.Kamera(None, None, protokoll="quatsch")


class Verhalten(Fall):
    def test_neu_verbinden_nach_trennung(self):
        sim = self.simulator("roh", lambda v, n: senden(v, anzahl=5 if n == 1 else 10 ** 6))
        self.kamera()
        self.warte(lambda: sim.anzahl >= 2 and len(self.bilder) > 10)
        self.assertEqual([z for z, _ in self.status], ["suche", "verbunden", "getrennt", "verbunden"])

    def test_neu_verbinden_nach_stillstand(self):
        def bedienen(verbindung, nummer):
            senden(verbindung, anzahl=5 if nummer == 1 else 10 ** 6)
            time.sleep(20)
        sim = self.simulator("roh", bedienen)
        with mock.patch.object(kamera, "ABRISS", 0.5):
            self.kamera()
            self.warte(lambda: sim.anzahl >= 2 and len(self.bilder) > 10)

    def test_kamera_wird_spaeter_eingeschaltet(self):
        self.kamera(protokoll="roh")
        self.warte(lambda: len(self.status) >= 2)
        self.simulator("roh", lambda v, n: senden(v))
        self.erkannt("Roh-JPEG")

    def test_stop_schnell_und_mehrfach(self):
        lagen = {"stumm": lambda v, n: time.sleep(20), "bild": lambda v, n: senden(v)}
        for name, bedienen in lagen.items():
            for familie in ("roh", "schnappschuss"):
                with self.subTest(name, familie=familie):
                    self.simulator(familie, bedienen)
                    k = self.kamera(protokoll=familie)
                    time.sleep(0.4)
                    beginn = time.monotonic()
                    k.stop()
                    self.assertLess(time.monotonic() - beginn, 1)
                    anzahl = len(self.bilder)
                    k.stop()
                    time.sleep(0.1)
                    self.assertEqual(len(self.bilder), anzahl)
        kamera.Kamera(None, None).stop()

    def test_fehler_in_rueckruf_beendet_thread_nicht(self):
        self.simulator("roh", lambda v, n: senden(v))
        gerufen = []

        def bild(jpeg, zeit):
            gerufen.append(jpeg)
            raise RuntimeError("Absicht")
        k = kamera.Kamera(bild, lambda *a: None, ip="127.0.0.1")
        self.addCleanup(k.stop)
        with mock.patch("builtins.print"):
            k.start()
            self.warte(lambda: len(gerufen) > 3)
            k.stop()

    def test_neustart(self):
        self.simulator("roh", lambda v, n: senden(v))
        k = self.kamera()
        self.warte(lambda: self.bilder)
        k.stop()
        self.bilder.clear()
        k.start()
        self.warte(lambda: self.bilder)

    def test_erreichbar(self):
        gut = self.simulator("roh", lambda v, n: senden(v))
        fremd = self.simulator("http", lambda v, n: v.sendall(b"HTTP/1.0 200 OK\r\n\r\nRouter"))
        stumm = self.simulator("inskam", lambda v, n: time.sleep(5))
        self.assertTrue(kamera.erreichbar("127.0.0.1", gut.port))
        self.assertFalse(kamera.erreichbar("127.0.0.1", fremd.port))
        self.assertFalse(kamera.erreichbar("127.0.0.1", stumm.port, timeout=0.3))
        self.assertFalse(kamera.erreichbar("127.0.0.1", freier_port(), timeout=0.3))

    def test_testkamera(self):
        k = kamera.Testkamera(lambda j, t: self.bilder.append(j), lambda *a: self.status.append(a))
        k.start()
        self.warte(lambda: len(self.bilder) >= 3)
        k.stop()
        self.assertEqual(p.jpeg_groesse(self.bilder[0]), (640, 480))
        self.assertNotEqual(self.bilder[0], self.bilder[2])

    @unittest.skipUnless(hasattr(socket, "SO_BINDTODEVICE"), "nur Linux")
    def test_bindung_an_interface(self):
        self.simulator("roh", lambda v, n: senden(v))
        self.assertTrue(p.Netz("lo").gebunden)
        self.assertFalse(p.Netz("gibtesnicht").gebunden)
        self.kamera(interface="lo")
        self.erkannt("Roh-JPEG")


class Ziele(unittest.TestCase):
    def lage(self, ssid, interface="wlan0", verbindung="u1", gateway="192.168.7.1"):
        werte = {"interface": interface, "aktive_ssid": ssid, "aktive_verbindung": verbindung, "gateway": gateway}
        flicken = mock.patch.multiple(wlan, **{n: mock.Mock(return_value=w) for n, w in werte.items()})
        flicken.start()
        self.addCleanup(flicken.stop)

    def test_kamera_wlan(self):
        self.lage("KSTOOLS CAM-1234")
        self.assertEqual(kamera.ziele(None, None),
                         ("wlan0", ["192.168.7.1", kamera.KAMERA_IP], ["192.168.7.1", kamera.KAMERA_IP], True))

    def test_heimnetz_wird_nicht_abgesucht(self):
        self.lage("Zuhause")
        self.assertEqual(kamera.ziele(None, None), ("wlan0", [kamera.KAMERA_IP], [], False))
        # selbst gewähltes WLAN gilt, solange es dasselbe bleibt
        self.assertTrue(kamera.ziele(None, "wlan0", "u1")[3])
        self.assertFalse(kamera.ziele(None, "wlan0", "u0")[3])

    def test_ohne_wlan(self):
        self.lage(None, interface=None)
        self.assertEqual(kamera.ziele(None, None), (None, [kamera.KAMERA_IP], [], False))
        self.assertEqual(kamera.ziele("127.0.0.1", None), (None, ["127.0.0.1"], ["127.0.0.1"], True))


class Diagnose(Fall):
    def test_bericht(self):
        sim = self.simulator("roh", lambda v, n: senden(v))
        with mock.patch.object(diagnose, "TCP_PORTS", (sim.port,)), \
                mock.patch.object(diagnose, "UDP_GRUESSE", ((freier_port(), b"x"),)), \
                mock.patch.object(diagnose, "griff_bericht", return_value=["Modell: X"]), mock.patch("builtins.print"):
            text = diagnose.bericht(ip="127.0.0.1")
        self.assertIn("Erkannt: Roh-JPEG", text)
        self.assertIn("320x240", text)
        self.assertIn(f"Offene TCP-Ports: {sim.port}", text)

    def test_keine_mac(self):
        text = diagnose.bereinigen("wlx001122334455 und 00:11:22:33:44:55")
        self.assertNotIn("334455", text)
        self.assertNotIn("33:44", text)


if __name__ == "__main__":
    unittest.main()
