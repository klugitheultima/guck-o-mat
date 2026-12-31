import io
import unittest
from dataclasses import replace

import numpy as np
from PIL import Image

from endoskop.bildverbesserung import VORGABEN, Einstellungen, Verbesserer

AUTO = VORGABEN["Automatisch"]


def jpeg(a, **mehr):
    puffer = io.BytesIO()
    bild = a if isinstance(a, Image.Image) else Image.fromarray(np.clip(a + 0.5, 0, 255).astype(np.uint8))
    bild.save(puffer, "JPEG", **{"quality": 85, **mehr})
    return puffer.getvalue()


def szene(breite=320, hoehe=240):
    x, y = np.meshgrid(np.linspace(0, 1, breite), np.linspace(0, 1, hoehe))
    a = np.dstack([30 + 50 * x, 34 + 45 * y, 40 + 40 * x * y])
    a[60:120, 80:160] += 25
    a[150:200, 200:203] = 15
    return a.astype(np.float32)


def fehler(bild, wahr):
    return float(np.sqrt(np.mean((np.asarray(bild, np.float32).mean(2) - wahr.mean(2)) ** 2)))


class BildverbesserungTest(unittest.TestCase):
    def setUp(self):
        self.zufall = np.random.default_rng(1)

    def verrauscht(self, a, staerke=4):
        return jpeg(a + self.zufall.normal(0, staerke, a.shape))

    def test_original_ist_unveraendert(self):
        daten = self.verrauscht(szene())
        v = Verbesserer()
        v.verarbeite(daten, AUTO)
        bild = v.verarbeite(daten, VORGABEN["Original"])
        self.assertEqual(bild.mode, "RGB")
        self.assertEqual(bild.tobytes(), Image.open(io.BytesIO(daten)).convert("RGB").tobytes())

    def test_ungewoehnliche_groessen_und_werte(self):
        v = Verbesserer(None)
        wild = Einstellungen(999, -5, 200, 300, 500, 101, True, 9.0, -3, 7)
        for groesse in ((1, 1), (2, 1), (1, 9), (7, 5), (15, 17), (16, 16), (17, 33), (641, 479)):
            for modus in ("RGB", "L", "CMYK"):
                daten = jpeg(Image.new(modus, groesse))
                for e in (*VORGABEN.values(), wild, Einstellungen(zoom=2.5), Einstellungen(rauschen=50, zoom=4)):
                    bild = v.verarbeite(daten, e)
                    self.assertEqual((bild.mode, bild.size), ("RGB", groesse))

    def test_defektes_bild_laesst_den_zustand_heil(self):
        v = Verbesserer()
        with self.assertRaises(OSError):
            v.verarbeite(b"kein jpeg", AUTO)
        v.verarbeite(self.verrauscht(szene()), AUTO)

    def test_entrauscht_ruhige_szene(self):
        a, v = szene(), Verbesserer(None)
        for _ in range(12):
            daten = self.verrauscht(a)
            bild = v.verarbeite(daten, Einstellungen(rauschen=60))
        self.assertLess(fehler(bild, a), 0.5 * fehler(Image.open(io.BytesIO(daten)).convert("RGB"), a))

    def test_bewegung_hinterlaesst_keine_geister(self):
        v = Verbesserer(None)
        for i in range(12):
            a = szene()
            a[100:140, 20 + 15 * i:60 + 15 * i] = (150, 140, 130)
            bild = v.verarbeite(self.verrauscht(a, 2), Einstellungen(rauschen=100))
        spur = np.asarray(bild, np.float32)[104:136, 24:180].mean(2) - a[104:136, 24:180].mean(2)
        self.assertLess(abs(spur.mean()), 1)
        self.assertLess(np.percentile(np.abs(spur), 99), 6)

    def test_szenenwechsel_und_neue_groesse(self):
        v = Verbesserer(None)
        for _ in range(5):
            v.verarbeite(self.verrauscht(szene()), AUTO)
        anders = 200 - szene()
        daten = jpeg(anders)
        bild = v.verarbeite(daten, Einstellungen(rauschen=60))
        self.assertLess(fehler(bild, anders), 2.5)
        self.assertEqual(v.verarbeite(jpeg(szene(200, 100)), AUTO).size, (200, 100))

    def test_automatisch_hellt_auf_ohne_farbstich(self):
        a = szene()
        a[:] = a.mean(2, keepdims=True)
        bild = np.asarray(Verbesserer(None).verarbeite(jpeg(a), AUTO), np.float32)
        self.assertGreater(bild.mean(), 1.3 * a.mean())
        self.assertGreater(bild.std(), 1.3 * a.std())
        self.assertLess(np.abs(bild.mean((0, 1)) - bild.mean()).max(), 2)

    def dunkel(self, pegel):
        """Fast schwarz mit leichtem Verlauf und Blaustich; JPEG macht daraus Stufen und Blöcke."""
        x = np.linspace(-1, 1, 320)
        a = np.dstack([np.tile(pegel + 2.5 * x, (240, 1)) + d for d in (-2, 0, 5)])
        return a.astype(np.float32)

    def test_schwarz_wird_kein_mosaik(self):
        for name, hoechstens in (("Automatisch", 25), ("Scharf", 25), ("Dunkle Stellen", 35)):
            v = Verbesserer(None)
            for _ in range(6):
                bild = v.verarbeite(jpeg(self.dunkel(8) + self.zufall.normal(0, 1, (240, 320, 3)), quality=50),
                                    VORGABEN[name])
            a = np.asarray(bild, np.float32)
            self.assertLess(a.mean(), hoechstens, name)
            self.assertLess(max(np.abs(np.diff(a, axis=0)).max(), np.abs(np.diff(a, axis=1)).max()), 5, name)
            self.assertLess(np.ptp(a, axis=2).max(), 14, name)

    def test_struktur_neben_schwarz_wird_sichtbar(self):
        a = self.dunkel(8)
        a[:, 220:] += 30
        a[100:140, 260:264] += 15
        vorher = Image.open(io.BytesIO(jpeg(a))).convert("L")
        nachher = Verbesserer(None).verarbeite(jpeg(a), AUTO).convert("L")

        def kontrast(bild):
            return bild.getpixel((262, 120)) - bild.getpixel((285, 120))
        self.assertGreater(kontrast(nachher), 1.4 * kontrast(vorher))
        self.assertLess(nachher.getpixel((60, 120)), 25)

    def test_kein_umschalten_an_der_schwelle(self):
        mittel = [np.asarray(Verbesserer(None).verarbeite(jpeg(self.dunkel(p), quality=95), AUTO)).mean()
                  for p in np.arange(5, 32, 1.0)]
        self.assertGreater(np.diff(mittel).min(), -1)
        self.assertLess(np.diff(mittel).max(), 9)

    def test_farbton_bleibt(self):
        a = szene()
        a[40:200, 40:280] = (110, 50, 35)
        ohne = replace(AUTO, weissabgleich=False, farbe=50)
        r, g, b = np.asarray(Verbesserer(None).verarbeite(jpeg(a), ohne), np.float32)[80:160, 100:220].mean((0, 1))
        self.assertGreater(r, 110)
        self.assertAlmostEqual((g - b) / (r - b), 15 / 75, delta=0.06)

    def test_schaerfen_ohne_saum(self):
        a = np.full((120, 160, 3), 60, np.float32)
        a[:, 80:] = 160
        bild = np.asarray(Verbesserer(None).verarbeite(jpeg(a, quality=98), Einstellungen(schaerfe=100)), np.float32)
        self.assertLess(bild.max(), 170)
        self.assertGreater(bild.min(), 50)

    def test_zoom(self):
        a = szene(320, 240)
        a[0:60, 0:80] = (200, 20, 20)
        bild = Verbesserer().verarbeite(jpeg(a), Einstellungen(zoom=4, x=0, y=0))
        self.assertEqual(bild.size, (320, 240))
        self.assertGreater(bild.getpixel((160, 120))[0], 180)

    def test_sparstufe_bei_langsamem_rechner(self):
        v = Verbesserer(zeitgrenze_ms=0.0001)
        daten = self.verrauscht(szene())
        for _ in range(40):
            bild = v.verarbeite(daten, AUTO)
        self.assertEqual((v.sparstufe, bild.size), (2, (320, 240)))
        self.assertGreater(np.asarray(bild).mean(), szene().mean())
        for _ in range(3000):
            v._zeit_pruefen(0.00001)
        self.assertEqual(v.sparstufe, 0)


if __name__ == "__main__":
    unittest.main()
