import io
import threading
import unittest

import cv2
import numpy as np
from PIL import Image

from endoskop.bestes_foto import FotoFehler, bestes_foto, schaerfe
from endoskop.bildverbesserung import VORGABEN, Abgebrochen


def jpeg(a):
    puffer = io.BytesIO()
    Image.fromarray(np.clip(a + 0.5, 0, 255).astype(np.uint8)).save(puffer, "JPEG", quality=80)
    return puffer.getvalue()


def welt(saat=1):
    z = np.random.default_rng(saat)
    g = 80 + cv2.GaussianBlur(z.normal(0, 250, (500, 640, 3)).astype(np.float32), (0, 0), 10)
    for _ in range(70):
        farbe = tuple(float(w) for w in z.integers(20, 200, 3))
        p, q = (tuple(int(w) for w in z.integers(0, 640, 2)) for _ in range(2))
        if z.random() < 0.5:
            cv2.circle(g, p, int(z.integers(4, 30)), farbe, 2)
        else:
            cv2.line(g, p, q, farbe, 2)
    return cv2.GaussianBlur(g, (0, 0), 0.8)


def fehler(bild, wahr):
    d = np.asarray(bild, np.float32).mean(2) - wahr.mean(2)
    return float(np.sqrt(np.mean(d[8:-8, 8:-8] ** 2)))


class BestesFotoTest(unittest.TestCase):
    def folge(self, schritt=(0.0, 0.0), winkel=0.0, anzahl=8, aendern=None):
        z, g = np.random.default_rng(2), welt()
        daten, wahr = [], []
        for i in range(anzahl):
            m = cv2.getRotationMatrix2D((320, 250), winkel * i, 1)
            m[:, 2] += (-150 + schritt[0] * i, -120 + schritt[1] * i)
            a = cv2.warpAffine(g, m, (320, 240), flags=cv2.INTER_LINEAR)
            if aendern:
                a = aendern(i, a)
            wahr.append(a)
            daten.append(jpeg(a + z.normal(0, 5, a.shape)))
        return daten, wahr

    def pruefe_besser(self, daten, wahr, faktor=0.75):
        e = bestes_foto(daten)
        einzeln = min(fehler(Image.open(io.BytesIO(d)).convert("RGB"), w) for d, w in zip(daten, wahr))
        self.assertLess(fehler(e.bild, wahr[e.schaerfster_index]), faktor * einzeln)
        return e

    def test_verschiebung_und_drehung(self):
        e = self.pruefe_besser(*self.folge((2.3, 1.4), 0.5))
        self.assertEqual((e.verwendet, e.bild.size), (8, (320, 240)))

    def test_bewegtes_teil_ohne_geist(self):
        def teil(i, a):
            a[80:130, 20 + 30 * i:60 + 30 * i] = (200, 190, 60)
            return a
        daten, wahr = self.folge((1.2, 0.6), aendern=teil)
        e = self.pruefe_besser(daten, wahr, 0.9)
        # Entlang der ganzen Bahn des Teils darf nichts schlechter sein als im Einzelbild.
        def abweichung(bild):
            d = np.abs(np.asarray(bild, np.float32) - wahr[e.schaerfster_index]).mean(2)[75:135]
            return cv2.blur(d, (9, 9))
        einzel = Image.open(io.BytesIO(daten[e.schaerfster_index])).convert("RGB")
        self.assertLess((abweichung(e.bild) - abweichung(einzel)).max(), 2)

    def test_unscharfe_bilder_bleiben_draussen(self):
        def verwackelt(i, a):
            return a if i in (3, 5) else cv2.blur(a, (11, 1))
        daten, wahr = self.folge((1.5, 0), aendern=verwackelt)
        e = bestes_foto(daten)
        self.assertIn(e.schaerfster_index, (3, 5))
        self.assertEqual(e.verwendet, 2)
        einzeln = fehler(Image.open(io.BytesIO(daten[e.schaerfster_index])).convert("RGB"), wahr[e.schaerfster_index])
        self.assertLess(fehler(e.bild, wahr[e.schaerfster_index]), einzeln)

    def test_rauschen_und_glanzlicht_sind_keine_schaerfe(self):
        grau = welt()[:240, :320].mean(2)
        unscharf = cv2.GaussianBlur(grau, (0, 0), 3) + np.random.default_rng(3).normal(0, 8, grau.shape)
        cv2.circle(unscharf, (160, 120), 40, 255.0, -1)
        self.assertGreater(schaerfe(grau.astype(np.float32)),
                           1.3 * schaerfe(np.clip(unscharf, 0, 255).astype(np.float32)))

    def test_nichts_passt_zusammen(self):
        daten = [jpeg(welt(s)[:240, :320]) for s in (1, 2, 3)]
        e = bestes_foto(daten)
        self.assertEqual(e.verwendet, 1)
        self.assertIn("Einzelbild", e.hinweis)
        einzel = Image.open(io.BytesIO(daten[e.schaerfster_index])).convert("RGB")
        self.assertEqual(e.bild.tobytes(), einzel.tobytes())

    def test_sonderfaelle(self):
        gut = jpeg(welt()[:240, :320])
        e = bestes_foto([b"kaputt", gut, jpeg(np.zeros((5, 3, 3)))], VORGABEN["Automatisch"])
        self.assertEqual((e.schaerfster_index, e.verwendet, e.bild.size), (1, 1, (320, 240)))
        self.assertEqual(bestes_foto([jpeg(np.zeros((1, 1, 3)))] * 2).bild.size, (1, 1))
        self.assertEqual(bestes_foto([jpeg(np.zeros((240, 320, 3)))] * 3).bild.size, (320, 240))
        for leer in ([], [b"x"]):
            with self.assertRaises(FotoFehler):
                bestes_foto(leer)

    def test_abbruch(self):
        halt = threading.Event()
        halt.set()
        with self.assertRaises(Abgebrochen):
            bestes_foto([jpeg(welt()[:240, :320])] * 3, abbruch=halt)


if __name__ == "__main__":
    unittest.main()
