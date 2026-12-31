import io
import random
import struct
import unittest

from PIL import Image

from endoskop import protokolle as p


def testbild(nummer=0, groesse=(320, 240)):
    bild = Image.effect_noise(groesse, 60).convert("RGB")
    bild.paste((nummer * 40 % 256, 90, 200), (0, 0, 40, 40))
    puffer = io.BytesIO()
    bild.save(puffer, "JPEG", quality=80)
    return puffer.getvalue()


BILDER = [testbild(n) for n in range(4)]


def stueckeln(daten, laenge):
    return [daten[i:i + laenge] for i in range(0, len(daten), laenge)]


def inskam_paket(jpeg, laenge=5000):
    teile = stueckeln(jpeg, laenge)
    return b"".join(p.inskam_nachricht(p.INSKAM_BILD, (bytes(18) if n == 0 else b"\0") + t)
                    for n, t in enumerate(teile))


def boundary_paket(jpeg):
    bild = bytearray(jpeg)
    bild[len(bild) // 2] ^= 0xFF
    kopf = bytearray(32)
    struct.pack_into("<I", kopf, 4, len(bild))
    return b"BoundaryS" + kopf + bild + b"BoundaryE"


def wifiview_pakete(jpeg, zaehler=1, laenge=1400):
    return [struct.pack("<BBHIIHHII", 0x66, 3, zaehler, len(jpeg), 0, n, len(t), 0, 0) + t
            for n, t in enumerate(stueckeln(jpeg, laenge))]


class Jpeg(unittest.TestCase):
    def test_pruefen(self):
        self.assertEqual(p.jpeg_groesse(BILDER[0]), (320, 240))
        self.assertEqual(p.jpeg_pruefen(BILDER[0] + bytes(9)), BILDER[0])
        for kaputt in (b"", p.SOI, BILDER[0][:-2], BILDER[0][:50], b"\0" + BILDER[0], p.SOI + bytes(100)):
            self.assertIsNone(p.jpeg_pruefen(kaputt))

    def test_strom_direkt_aneinander_in_beliebigen_stuecken(self):
        zufall = random.Random(1)
        for _ in range(20):
            daten, strom, fertig = BILDER[0][700:] + b"".join(BILDER), p.JpegStrom(), []
            while daten:
                n = zufall.choice((1, 7, 1460, 9000))
                fertig += strom.fuettern(daten[:n])
                daten = daten[n:]
            self.assertEqual(fertig, BILDER)

    def test_strom_abgebrochenes_bild_und_muell(self):
        strom = p.JpegStrom()
        daten = BILDER[0][:5000] + BILDER[1] + b"--grenze\r\n\r\n" + p.SOI + b"\xff\0" + BILDER[2]
        self.assertEqual(strom.fuettern(daten), BILDER[1:3])

    def test_strom_begrenzt_speicher(self):
        strom = p.JpegStrom()
        strom.fuettern(BILDER[0][:3000])
        for _ in range(10):
            strom.fuettern(bytes(1 << 20))
        self.assertLessEqual(len(strom.puffer), p.MAX_JPEG)
        self.assertEqual(strom.fuettern(BILDER[1] + BILDER[2])[-1], BILDER[2])


class Parser(unittest.TestCase):
    def test_inskam(self):
        parser, fertig = p.InskamParser(), []
        daten = b"xx" + inskam_paket(BILDER[0]) + p.inskam_nachricht(5) + inskam_paket(BILDER[1])
        for teil in stueckeln(daten, 333):
            fertig += parser.fuettern(teil)
        self.assertEqual(fertig, BILDER[:2])

    def test_boundary(self):
        parser, fertig = p.BoundaryParser(), []
        daten = b"xx" + boundary_paket(BILDER[0]) + boundary_paket(BILDER[1])[:4000] + boundary_paket(BILDER[2]) \
            + boundary_paket(BILDER[3])
        for teil in stueckeln(daten, 777):
            fertig += parser.fuettern(teil)
        self.assertEqual(fertig[0], BILDER[0])
        self.assertEqual(fertig[-1], BILDER[3])

    def test_wifiview_reihenfolge_verlust_doppelt(self):
        sammler = p.WifiviewSammler()
        a, b, c = (wifiview_pakete(BILDER[n], n) for n in range(3))
        del b[2]
        pakete = a[::-1] + a[:1] + b + [b"", b"\x66", bytes(40), b"\x66" * 200] + c + c[-1:]
        self.assertEqual([j for x in pakete for j in sammler.fuettern(x)], [BILDER[0], BILDER[2]])
        self.assertLessEqual(len(sammler.bilder), sammler.OFFEN)

    def test_wifiview_ohne_zaehler(self):
        sammler = p.WifiviewSammler()
        pakete = [x for _ in range(3) for x in wifiview_pakete(BILDER[0], 1)]
        del pakete[1]
        self.assertEqual([j for x in pakete for j in sammler.fuettern(x)], [BILDER[0]] * 2)

    def test_zufallsdaten(self):
        zufall = random.Random(2)
        for klasse in (p.JpegStrom, p.InskamParser, p.BoundaryParser, p.WifiviewSammler):
            parser = klasse()
            for _ in range(300):
                anfang = zufall.choice((b"", p.SOI + b"\xff", p.INSKAM_KOPF, b"BoundaryS", b"\x66\x01"))
                self.assertEqual(parser.fuettern(anfang + zufall.randbytes(zufall.randrange(200))), [])


if __name__ == "__main__":
    unittest.main()
