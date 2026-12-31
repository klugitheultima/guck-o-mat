"""Künstliche Videos mit bekannter Bewegung: Reflexe, Rauschen, Unschärfe, Verschwinden und Wiederkehr."""
import math
import os
import subprocess
import tempfile
import threading
import unittest

import cv2
import numpy as np

from endoskop import verfolgung as vf
from endoskop.aufnahme import ffmpeg_pfad
from endoskop.markierungen import Markierung, beidatei, loeschen

B, H, RATE = 480, 360, 15


def oberflaeche(saat, n=1100):
    zufall = np.random.default_rng(saat)
    t = np.zeros((n, n), np.float32)
    for weite, staerke in ((40, 16), (14, 13), (5, 10), (2, 8)):
        a = cv2.GaussianBlur(zufall.normal(0, 1, (n, n)).astype(np.float32), (0, 0), weite)
        t += a / a.std() * staerke
    for _ in range(150):
        p = zufall.integers(0, n, 2)
        cv2.line(t, p.tolist(), (p + zufall.integers(-50, 50, 2)).tolist(), float(zufall.normal(0, 45)), 2, cv2.LINE_AA)
    return t + 95


def kamera(x=550.0, y=550.0, zoom=1.0, winkel=0.0):
    c, s = math.cos(winkel) * zoom, math.sin(winkel) * zoom
    m = np.array([[c, -s, 0], [s, c, 0]])
    m[:, 2] = np.array([B / 2, H / 2]) - m[:, :2] @ np.array([x, y])
    return m


def film(pfad, flaeche, bahn, rauschen=6, unscharf=(), davor=None):
    """Schreibt das Video wie die Aufnahme, mit wandernden Reflexen und Lichtabfall zum Rand."""
    zufall = np.random.default_rng(1)
    ys, xs = np.mgrid[0:H, 0:B].astype(np.float32)
    licht = 0.25 + 0.85 * np.exp(-((xs - B / 2) / 260) ** 2 - ((ys - H / 2) / 200) ** 2)
    lauf = subprocess.Popen(
        [ffmpeg_pfad(), "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{B}x{H}",
         "-framerate", str(RATE), "-i", "-", "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", pfad], stdin=subprocess.PIPE)
    for i, m in enumerate(bahn):
        b = cv2.warpAffine(flaeche, m, (B, H), borderMode=cv2.BORDER_REFLECT)
        if i in unscharf:
            b = cv2.blur(b, (15, 5))
        if davor:
            b = davor(b, i)
        b = b * licht
        for k, (x, y) in enumerate(((240, 40), (130, 250), (370, 200))):
            x, y = x + 25 * math.sin(i * 0.3 + k), y + 18 * math.cos(i * 0.2 + 2 * k)
            b += 420 * np.exp(-((xs - x) ** 2 + (ys - y) ** 2) / 200)
        lauf.stdin.write(np.clip(b + zufall.normal(0, rauschen, b.shape), 0, 255).astype(np.uint8).tobytes())
    lauf.stdin.close()
    if lauf.wait():
        raise RuntimeError("ffmpeg")


def marken(zeit, orte=((0.5, 0.5), (0.35, 0.4), (0.62, 0.65))):
    (a, b), (c, d), (e, f) = orte
    return [Markierung.neu("punkt", [(a, b)], "Punkt", 0, zeit),
            Markierung.neu("kreis", [(c, d), (c + 0.06, d)], "Kreis", 1, zeit),
            Markierung.neu("frei", [(e - .05, f - .05), (e + .05, f - .04), (e + .04, f + .06), (e - .04, f + .05)],
                           "Fläche", 2, zeit)]


class Verfolgen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ordner = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.ordner.cleanup)
        cls.flaeche = oberflaeche(3)

    def pfad(self, name):
        return os.path.join(self.ordner.name, name + ".mp4")

    def pruefen(self, spuren, liste, bahn, anfang, sichtbar=0.9, im_bild=lambda i, x, y: True):
        """Fehler gegen die wahre Bahn. Zeigt nie falsch: höchstens 4 Bildpunkte daneben."""
        zurueck = vf._umkehr(bahn[anfang])
        for m in liste:
            ort = np.array(vf.mitte(m.art, m.punkte)) * (B, H)
            gesehen, moeglich, fehler = 0, 0, []
            for i, k in enumerate(bahn):
                x, y = vf._auf(vf._nach(k, zurueck), ort[None])[0]
                da = 0 <= x < B and 0 <= y < H and im_bild(i, x, y)
                lage = spuren.lagen(i / RATE)[m.id]
                moeglich += da
                if lage.sichtbar:
                    gesehen += da
                    fehler.append(math.hypot(lage.x * B - x, lage.y * H - y))
            self.assertLess(max(fehler), 4.0, m.text)
            self.assertLess(np.median(fehler), 0.8, m.text)
            self.assertGreaterEqual(gesehen / moeglich, sichtbar, m.text)

    def test_schwenk_zoom_rollen_vorwaerts_und_rueckwaerts(self):
        bahn = [kamera(550 + 60 * math.sin(i / 9), 550 + 30 * math.sin(i / 6), math.exp(0.3 * math.sin(i / 11)),
                       0.9 * math.sin(i / 12)) for i in range(45)]
        film(self.pfad("a"), self.flaeche, bahn, rauschen=9, unscharf=(12, 13, 30))
        liste = marken(20 / RATE)
        anteile = []
        spuren = vf.verfolgen(self.pfad("a"), liste, anteile.append)
        self.pruefen(spuren, liste, bahn, 20)
        self.assertEqual((anteile[0], anteile[-1]), (0.0, 1.0))
        self.assertEqual(anteile, sorted(anteile))
        relativ = vf._nach(bahn[40], vf._umkehr(bahn[20]))
        lage = spuren.lagen(40 / RATE)[liste[2].id]
        self.assertAlmostEqual(lage.skala, vf._skala(relativ), delta=0.04)
        self.assertAlmostEqual(lage.drehung, math.degrees(vf._winkel(relativ)), delta=2)

        # Speichern, laden, übernehmen
        spuren.speichern(self.pfad("a"))
        geladen = vf.Spuren.laden(self.pfad("a"))
        for zeit in (0.0, 1.0, 2.9):
            for id_, alt in spuren.lagen(zeit).items():
                neu = geladen.lagen(zeit)[id_]
                self.assertEqual(alt.sichtbar, neu.sichtbar)
                self.assertAlmostEqual(alt.x, neu.x, 4)
        wieder = vf.verfolgen(self.pfad("a"), liste, vorhandene=geladen)
        self.assertEqual(wieder.lagen(1.0), geladen.lagen(1.0))

        # Seit dem Verfolgen verschoben: nur noch am Anker zu sehen
        liste[0].punkte = [(0.2, 0.2)]
        self.assertFalse(geladen.aktuell(liste[0]))
        self.assertNotIn(liste[0].id, geladen.lagen(0.2, liste))
        self.assertAlmostEqual(geladen.lagen(20 / RATE, liste)[liste[0].id].x, 0.2)
        liste[1].von, liste[1].bis = 1.0, 2.0
        self.assertNotIn(liste[1].id, geladen.lagen(0.5, liste))
        self.assertIn(liste[1].id, geladen.lagen(1.5, liste))

        with open(beidatei(self.pfad("a"), ".spuren"), "w") as datei:
            datei.write('{"version": 1, "zeiten": [')
        self.assertIsNone(vf.Spuren.laden(self.pfad("a")))
        loeschen(self.pfad("a"))

    def test_verschwindet_und_kommt_wieder(self):
        bahn = [kamera(550 + (380 * math.sin(math.pi * (i - 8) / 34) if 8 < i < 42 else 0)) for i in range(55)]
        film(self.pfad("b"), self.flaeche, bahn)
        liste = marken(4 / RATE)
        spuren = vf.verfolgen(self.pfad("b"), liste)
        self.pruefen(spuren, liste, bahn, 4, sichtbar=0.8)
        for m in liste:
            self.assertFalse(spuren.lagen(25 / RATE)[m.id].sichtbar)
            self.assertTrue(spuren.lagen(52 / RATE)[m.id].sichtbar)
            (_, weg), (wieder, _) = spuren.bereiche_sichtbar(m.id)
            self.assertLess(weg, wieder)
            # Ausgeblendet wird vor dem Verlust, nicht danach.
            self.assertLess(spuren.lagen(weg - 0.03)[m.id].deckkraft, 0.5)

    def test_hindernis_nimmt_die_markierung_nicht_mit(self):
        fremd = oberflaeche(8, 500)

        def davor(b, i):
            x = -300 + 16 * i
            a, e = max(0, x), min(B, x + 300)
            if e > a:
                b = b.copy()
                b[:, a:e] = fremd[:H, a - x:e - x]
            return b
        bahn = [kamera(550 + 15 * math.sin(i / 8)) for i in range(52)]
        film(self.pfad("c"), self.flaeche, bahn, davor=davor)
        liste = marken(1 / RATE)
        spuren = vf.verfolgen(self.pfad("c"), liste)
        self.pruefen(spuren, liste, bahn, 1, sichtbar=0.75,
                     im_bild=lambda i, x, y: not -340 + 16 * i < x < 40 + 16 * i)

    def test_ohne_halt_wird_nichts_behauptet(self):
        """Glatte Fläche, Rillen und Gitter: lieber gar nicht zeigen."""
        ys, xs = np.mgrid[0:1100, 0:1100]
        bahn = [kamera(550 + 90 * math.sin(i / 4)) for i in range(20)]
        for name, muster in (("glatt", np.full(xs.shape, 95.0)), ("rillen", 95 + 50 * np.sign(np.sin(ys / 6))),
                             ("gitter", 95 + 40 * np.sin(xs / 5) * np.sin(ys / 5))):
            film(self.pfad(name), muster.astype(np.float32), bahn)
            liste = marken(5 / RATE)
            spuren = vf.verfolgen(self.pfad(name), liste)
            for m in liste:
                self.assertLess(spuren.sichtbarer_anteil(m.id), 0.1, name)

    def test_korrektur_laeuft_durch_alle_anker(self):
        bahn = [kamera(550 + 2 * i) for i in range(40)]
        film(self.pfad("d"), self.flaeche, bahn)
        m = Markierung.neu("kreis", [(0.6, 0.5), (0.66, 0.5)], "Kreis", 0, 5 / RATE)
        # Der Benutzer schiebt sie bei Bild 30 um 3 Punkte neben die berechnete Lage.
        x = 0.6 - (2 * 25 - 3) / B
        m.korrigieren(30 / RATE, [(x, 0.5), (x + 0.06, 0.5)])
        spuren = vf.verfolgen(self.pfad("d"), [m])
        for bild, versatz in ((5, 0), (17, 1.5), (30, 3), (38, 3)):
            lage = spuren.lagen(bild / RATE)[m.id]
            self.assertTrue(lage.sichtbar)
            self.assertAlmostEqual(lage.x * B, 0.6 * B - 2 * (bild - 5) + versatz, delta=0.8)

    def test_abbruch_und_fehler(self):
        film(self.pfad("e"), self.flaeche, [kamera(550 + i) for i in range(20)])
        stopp = threading.Event()

        def fortschritt(anteil):
            if anteil > 0.3:
                stopp.set()
        with self.assertRaises(vf.Abgebrochen):
            vf.verfolgen(self.pfad("e"), marken(0.5), fortschritt, stopp)
        with self.assertRaises(vf.Abgebrochen):
            vf.verfolgen(self.pfad("e"), marken(0.5), abbruch=lambda: True)
        self.assertEqual([t for t in threading.enumerate() if t.name.startswith("verfolgung")], [])
        for inhalt in (None, b"", b"kein Video"):
            if inhalt is not None:
                with open(self.pfad("kaputt"), "wb") as datei:
                    datei.write(inhalt)
            with self.assertRaises(vf.VerfolgungsFehler):
                vf.verfolgen(self.pfad("kaputt"), marken(0.0))


if __name__ == "__main__":
    unittest.main()
