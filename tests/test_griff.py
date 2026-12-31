import socket
import threading
import time
import unittest
from unittest import mock

from endoskop import diagnose, griff

INFO = bytes.fromhex("4a48434d4420002c0000000000000000000000000000000059504331333041000000000000000000"
                     "160015030f00020000000002")


class Deuten(unittest.TestCase):
    def test_bekannt(self):
        faelle = ((INFO, ("modell", "YPC130A")), (b"JHCMD\0\1", ("taste", "foto")), (b"JHCMD\0\2\0\0", ("taste", "video")),
                  (b"JHCMD\x10\x13", ("akku", ("stufe", 3))), (b"JHCMD\x10\x21\x55", ("akku", ("wert", 0x55))))
        for paket, erwartet in faelle:
            self.assertEqual(griff.deuten(paket), erwartet)

    def test_unbekannt(self):
        for paket in (b"", b"JHCMD", b"JHCMD\0", b"JHCMD\0\3", b"JHCMD\x10\x21", b"JHCMD\x20\0", b"XHCMD\0\1",
                      b"JHCMD\x20\0" + b"\xff" * 45, b"\0" * 60):
            self.assertIsNone(griff.deuten(paket))


class Simulator(unittest.TestCase):
    def setUp(self):
        self.kamera = self.socket()
        self.anfragen, self.ziel, self.gemeldet = [], None, []
        threading.Thread(target=self.antworten, daemon=True).start()
        with self.socket() as frei:
            lokal = frei.getsockname()[1]
        flicken = mock.patch.multiple(griff.Griff, KAMERA_PORT=self.kamera.getsockname()[1], LOKALER_PORT=lokal,
                                      RUHE=0.3, ABSTAND=0.2, ABSTAND_ANFANG=0.1, NEUER_VERSUCH=0.05)
        flicken.start()
        self.addCleanup(flicken.stop)

    def socket(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        self.addCleanup(sock.close)
        return sock

    def antworten(self):
        try:
            while True:
                paket, self.ziel = self.kamera.recvfrom(100)
                self.anfragen.append(paket)
                self.kamera.sendto(INFO, self.ziel)
        except OSError:
            pass

    def griff(self, ip="127.0.0.1"):
        g = griff.Griff(lambda t: self.gemeldet.append(t), lambda *a: self.gemeldet.append(a),
                        lambda m: self.gemeldet.append(m), ip=ip)
        self.addCleanup(g.stop)
        g.start()
        return g

    def warte(self, bedingung):
        ende = time.monotonic() + 5
        while not bedingung():
            self.assertLess(time.monotonic(), ende, self.gemeldet)
            time.sleep(0.005)

    def senden(self, *pakete):
        for paket in pakete:
            self.kamera.sendto(paket, self.ziel)

    def test_ablauf(self):
        g = self.griff()
        self.warte(lambda: g.modell)
        self.senden(b"\xff" * 9, b"JHCMD\0\1", b"JHCMD\x10\x13", b"JHCMD\x10\x13", b"JHCMD\0\2", b"JHCMD\x77\1", b"JHCMD\x77\1")
        self.warte(lambda: "video" in self.gemeldet and len(g.unbekannt) == 2)
        self.warte(lambda: len(self.anfragen) >= 4)
        self.assertEqual(self.gemeldet, ["YPC130A", "foto", ("stufe", 3), "video"])
        self.assertEqual(g.unbekannt, ["ff" * 9, b"JHCMD\x77\1".hex()])
        self.assertEqual(set(self.anfragen), {b"JHCMD\x20\x00"})

    def test_gehaltene_taste_zaehlt_einmal(self):
        g = self.griff()
        self.warte(lambda: g.modell)
        for _ in range(12):             # länger als RUHE
            self.senden(b"JHCMD\0\1")
            time.sleep(0.04)
        self.assertEqual(self.gemeldet.count("foto"), 1)
        time.sleep(0.5)
        self.senden(b"JHCMD\0\1")
        self.warte(lambda: self.gemeldet.count("foto") == 2)

    def test_fremder_absender(self):
        with mock.patch.object(griff.Griff, "KAMERA_PORT", 9):
            g = self.griff(ip="127.0.0.2")
            self.warte(lambda: g.empfangsbereit)
            with self.socket() as fremd:
                for _ in range(5):
                    fremd.sendto(b"JHCMD\0\1", ("127.0.0.1", g.LOKALER_PORT))
                    time.sleep(0.02)
        self.assertEqual((self.gemeldet, g.unbekannt), ([], []))

    def test_port_belegt_dann_frei(self):
        sperre = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(sperre.close)
        sperre.bind(("", griff.Griff.LOKALER_PORT))
        g = self.griff()
        time.sleep(0.15)
        self.assertFalse(g.empfangsbereit)
        self.assertEqual(self.anfragen, [])
        sperre.close()
        self.warte(lambda: g.modell)

    def test_stop_neustart_und_fehler_im_rueckruf(self):
        g = self.griff()
        self.warte(lambda: g.modell)
        beginn = time.monotonic()
        g.stop()
        g.stop()
        self.assertLess(time.monotonic() - beginn, 1)
        anzahl = len(self.anfragen)
        time.sleep(0.3)
        self.assertLessEqual(len(self.anfragen), anzahl + 1)
        g._rueckrufe["taste"] = lambda t: 1 / 0
        g.start()
        self.warte(lambda: len(self.anfragen) > anzahl + 1)
        with mock.patch("builtins.print") as ausgabe:
            self.senden(b"JHCMD\0\1")
            self.warte(lambda: ausgabe.called)
        self.senden(b"JHCMD\x10\x15")
        self.warte(lambda: ("stufe", 5) in self.gemeldet)
        griff.Griff(None).stop()

    def test_diagnose(self):
        threading.Timer(0.2, lambda: self.senden(b"JHCMD\0\1", b"JHCMD\x77\1")).start()
        text = "\n".join(diagnose.griff_bericht("127.0.0.1", None, dauer=0.5))
        self.assertIn("Modell: YPC130A", text)
        self.assertIn("Tasten: foto", text)
        self.assertIn("4a48434d447701", text)


if __name__ == "__main__":
    unittest.main()
