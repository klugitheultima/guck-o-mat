import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import cv2
import numpy as np
from PIL import Image

from endoskop import video_nachbearbeitung as V
from endoskop.video_nachbearbeitung import Abgebrochen, Bearbeitung, VideoFehler


def schreibe(pfad, bilder, rate="30"):
    with V._Schreiber(pfad, rate) as s:
        for a in bilder:
            s.bild(np.clip(np.asarray(a, np.float32) + 0.5, 0, 255).astype(np.uint8))
        s.fertig()


def lies(pfad):
    info = V._info(pfad)
    with V._Leser(pfad, info) as leser:
        return info, list(leser)


def nummeriert(nummer):
    """Bild, das seine Nummer als Balkenmuster trägt."""
    a = np.full((96, 128, 3), 60, np.uint8)
    for bit in range(8):
        if nummer >> bit & 1:
            a[8:40, bit * 16:bit * 16 + 16] = 200
    a[56:, :64] = (170, 60, 50)
    a[56:, 64:] = (50, 80, 160)
    return a


def nummer(a):
    return sum(1 << bit for bit in range(8) if a[14:34, bit * 16 + 4:bit * 16 + 12].mean() > 130)


def textur():
    z = np.random.default_rng(1)
    g = np.full((900, 900, 3), 90, np.float32)
    for _ in range(500):
        cv2.circle(g, tuple(int(w) for w in z.integers(0, 900, 2)), int(z.integers(3, 25)),
                   tuple(float(w) for w in z.integers(20, 220, 3)), -1)
    return cv2.GaussianBlur(g, (0, 0), 1)


def ansicht(g, x, y, winkel=0.0):
    m = cv2.getRotationMatrix2D((450, 450), winkel, 1)
    m[:, 2] -= (290 + x, 330 + y)
    return cv2.warpAffine(g, m, (320, 240))


class VideoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ordner_alles = tempfile.TemporaryDirectory(prefix="Endoskop Prüfung ä ")
        cls.addClassCleanup(cls.ordner_alles.cleanup)
        cls.zahlen = os.path.join(cls.ordner_alles.name, "Zahlen, [ö]'s: 100%.mp4" if os.name != "nt" else "Zahl ö.mp4")
        schreibe(cls.zahlen, [nummeriert(i) for i in range(90)])

    def setUp(self):
        self.ordner = os.path.join(self.ordner_alles.name, self.id().rsplit(".", 1)[1] + " ü")
        os.mkdir(self.ordner)
        self.ziel = os.path.join(self.ordner, "neu ß.mp4")

    def test_schnitt_ist_bildgenau(self):
        with open(self.zahlen, "rb") as datei:
            vorher = datei.read()
        for anfang, ende, erwartet in ((0.0, None, range(90)), (17 / 30, 1.5, range(17, 45)),
                                       (71 / 30, 99, range(71, 90)), (1.0, 1.001, range(30, 31))):
            ziel = os.path.join(self.ordner, f"{anfang}.mp4")
            stand = []
            V.video_bearbeiten(self.zahlen, ziel, Bearbeitung(anfang, ende), stand.append)
            info, bilder = lies(ziel)
            self.assertEqual([nummer(a) for a in bilder], list(erwartet))
            self.assertAlmostEqual(info.dauer, len(erwartet) / 30, delta=1 / 30)
            self.assertEqual((stand[-1], stand), (1.0, sorted(stand)))
        with open(self.zahlen, "rb") as datei:
            self.assertEqual(datei.read(), vorher)
        self.assertEqual(len(os.listdir(self.ordner)), 4)

    def test_gebrochene_bildrate(self):
        quelle = os.path.join(self.ordner, "q.mp4")
        schreibe(quelle, [nummeriert(i) for i in range(60)], "30000/1001")
        V.video_bearbeiten(quelle, self.ziel, Bearbeitung(20 * 1.001 / 30, 40 * 1.001 / 30))
        info, bilder = lies(self.ziel)
        self.assertEqual((info.rate, [nummer(a) for a in bilder]), ("30000/1001", list(range(20, 40))))

    def test_vorschau_gleicht_dem_ergebnis(self):
        original = lies(self.zahlen)[1][5]
        for b in (Bearbeitung(), Bearbeitung(helligkeit=65, kontrast=70, farbe=75, waerme=70),
                  Bearbeitung(schwarzweiss=True, kontrast=30, drehen=90),
                  Bearbeitung(helligkeit=30, farbe=20, waerme=20, drehen=270, spiegeln=True)):
            ziel = os.path.join(self.ordner, f"{hash(b)}.mp4")
            V.video_bearbeiten(self.zahlen, ziel, b)
            vorschau = np.asarray(V.bild_anwenden(Image.fromarray(original), b), np.float32)
            ergebnis = lies(ziel)[1][5].astype(np.float32)
            self.assertEqual(vorschau.shape, ergebnis.shape)
            self.assertLess(np.abs(vorschau - ergebnis).mean(), 2)
            for y, x in ((10, 10), (10, -10), (-10, 10), (-10, -10)):
                self.assertLess(np.abs(vorschau[y, x] - ergebnis[y, x]).max(), 6)

    def test_bild_anwenden(self):
        a = nummeriert(5)
        bild = Image.fromarray(a)
        self.assertEqual(V.bild_anwenden(bild, Bearbeitung()).tobytes(), a.tobytes())
        grau = np.asarray(V.bild_anwenden(bild, Bearbeitung(schwarzweiss=True, waerme=90)))
        self.assertTrue((grau[..., 0] == grau[..., 2]).all())
        warm = np.asarray(V.bild_anwenden(bild, Bearbeitung(waerme=80)))[45, 5].astype(int)
        self.assertGreater(warm[0], warm[2] + 10)
        self.assertGreater(np.asarray(V.bild_anwenden(bild, Bearbeitung(helligkeit=80))).mean(), a.mean() + 10)
        self.assertEqual(V.bild_anwenden(bild, Bearbeitung(drehen=90)).size, (96, 128))

    def test_glaetten_beruhigt_und_behaelt_die_dauer(self):
        z, g = np.random.default_rng(4), textur()
        quelle = os.path.join(self.ordner, "wackelt.mp4")
        bilder = [ansicht(g, x + i, y, w) + z.normal(0, 3, (240, 320, 3))
                  for i, (x, y, w) in enumerate(z.normal(0, (4, 4, 0.5), (45, 3)))]
        bilder[20] = cv2.blur(bilder[20], (25, 25))     # unscharfes Einzelbild bleibt erhalten
        schreibe(quelle, bilder)
        V.video_glaetten(quelle, self.ziel, "mittel")

        def ruck(folge):
            s = [m for m in V._analysieren(folge)[0][1:] if m is not None]
            return np.abs(np.diff([(m[0, 2], m[1, 2]) for m in s], axis=0)).mean()
        info, neu = lies(self.ziel)
        self.assertEqual((len(neu), info.dauer, neu[0].shape), (45, 1.5, (240, 320, 3)))
        self.assertLess(ruck(neu), 0.2 * ruck(lies(quelle)[1]))
        self.assertLess(cv2.Laplacian(neu[20], cv2.CV_32F).std(), 0.6 * cv2.Laplacian(neu[30], cv2.CV_32F).std())

    def test_glaetten_bringt_keine_unruhe_in_ruhige_bilder(self):
        """Kontrastarm und verrauscht, wie die echte Kamera."""
        z = np.random.default_rng(9)
        flau = 60 + 0.04 * (ansicht(textur(), 0, 0) - 90)
        flau += np.linspace(0, 40, 320)[:, None]
        schritte, form = V._analysieren([np.clip(flau + z.normal(0, 3, flau.shape), 0, 255).astype(np.uint8)
                                         for _ in range(30)])
        orte = np.array([m[:2, 2] for m in V._ausgleich(schritte, form, V.STUFEN["mittel"], 30)])
        self.assertLess(np.abs(np.diff(orte, axis=0)).max(), 0.1)

    def test_ueberlagerung(self):
        aufrufe = []

        def einfach(bild, zeit):
            aufrufe.append((zeit, bild.size))
            a = np.array(bild)
            a[42:54, 4:30] = (255, 0, 255)
            return Image.fromarray(a)

        V.video_bearbeiten(self.zahlen, self.ziel, Bearbeitung(1, 1.2, schwarzweiss=True, spiegeln=True),
                           ueberlagerung=einfach)
        self.assertEqual(aufrufe, [((30 + i) / 30, (128, 96)) for i in range(6)])
        farbe = lies(self.ziel)[1][3][48, 128 - 17].astype(int)      # mitgespiegelt, aber nicht entfärbt
        self.assertLess(np.abs(farbe - (255, 0, 255)).max(), 12)

        def gerichtet(bild, zeit, ausrichtung=(0, False)):
            aufrufe.append((ausrichtung, bild.size))
            return bild
        aufrufe.clear()
        V.video_bearbeiten(self.zahlen, os.path.join(self.ordner, "b.mp4"),
                           Bearbeitung(ende=0.1, drehen=90, spiegeln=True), ueberlagerung=gerichtet)
        self.assertEqual(aufrufe, [((90, True), (96, 128))] * 3)

    def test_markierung_wandert_beim_glaetten_mit_dem_inhalt(self):
        z, g = np.random.default_rng(6), textur()
        lagen = z.normal(0, 5, (30, 2))
        quelle = os.path.join(self.ordner, "q.mp4")
        schreibe(quelle, [ansicht(g, x, y) for x, y in lagen])

        def punkt(bild, zeit):
            x, y = lagen[round(zeit * 30)]
            a = np.array(bild)
            cv2.circle(a, (round(150 - x), round(120 - y)), 6, (255, 0, 255), -1)
            return Image.fromarray(a)
        for drehen in (0, 90):
            ziel = os.path.join(self.ordner, f"{drehen}.mp4")
            V.video_bearbeiten(quelle, ziel, Bearbeitung(glaetten="stark", drehen=drehen), ueberlagerung=punkt)
            orte = []
            for a in lies(ziel)[1]:
                a = a.astype(int)
                orte.append(np.argwhere(np.minimum(a[..., 0], a[..., 2]) - a[..., 1] > 150).mean(0))
            self.assertLess(np.std(orte, 0).max(), 2.5)     # vorher rund 5

    def test_drehmatrix_passt_zu_umformen(self):
        for drehen in (0, 90, 180, 270):
            for spiegeln in (False, True):
                a = np.zeros((5, 8), np.uint8)
                a[1, 2] = 255
                neu = np.asarray(V.umformen(Image.fromarray(a), drehen, spiegeln))
                x, y, _ = V._drehmatrix(8, 5, drehen, spiegeln) @ (2, 1, 1)
                self.assertEqual(neu[round(y), round(x)], 255)

    def test_fehler_und_abbruch_hinterlassen_nichts(self):
        kaputt = os.path.join(self.ordner, "kaputt.mp4")
        with open(kaputt, "wb") as datei:
            datei.write(b"kein Video" * 100)
        halt = iter([False] * 6)
        for quelle, b, mehr, art in (
                (kaputt, Bearbeitung(), {}, VideoFehler),
                (kaputt + "x", Bearbeitung(), {}, VideoFehler),
                (self.zahlen, Bearbeitung(2, 1), {}, VideoFehler),
                (self.zahlen, Bearbeitung(50), {}, VideoFehler),
                (self.zahlen, Bearbeitung(-1), {}, VideoFehler),
                (self.zahlen, Bearbeitung(glaetten="wild"), {}, VideoFehler),
                (self.zahlen, Bearbeitung(), {"abbruch": lambda: next(halt, True)}, Abgebrochen),
                (self.zahlen, Bearbeitung(), {"ueberlagerung": lambda b, t: 1 / 0}, ZeroDivisionError)):
            open(self.ziel, "wb").close()      # Platzhalter wie von aufnahme.neue_datei
            with self.assertRaises(art) as gefangen:
                V.video_bearbeiten(quelle, self.ziel, b, **mehr)
            if art is VideoFehler and b != Bearbeitung(glaetten="wild"):
                self.assertEqual(os.listdir(self.ordner), ["kaputt.mp4"])
        os.path.exists(self.ziel) and os.unlink(self.ziel)
        self.assertEqual(os.listdir(self.ordner), ["kaputt.mp4"])

    def test_schreibfehler_von_ffmpeg(self):
        voll = subprocess.Popen
        with mock.patch.object(V, "_ffmpeg", return_value=os.path.join(self.ordner, "fehlt")):
            with self.assertRaises(VideoFehler):
                V.video_bearbeiten(self.zahlen, self.ziel, Bearbeitung())
        self.assertIs(subprocess.Popen, voll)
        self.assertIn("Speicherplatz", V._meldung("av_interleaved_write_frame(): No space left on device"))

    def test_nie_ueberschreiben(self):
        with self.assertRaises(VideoFehler):
            V.video_bearbeiten(self.zahlen, self.zahlen, Bearbeitung())
        with open(self.ziel, "wb") as datei:
            datei.write(b"wichtig")
        with self.assertRaises(VideoFehler):
            V.video_bearbeiten(self.zahlen, self.ziel, Bearbeitung())
        with open(self.ziel, "rb") as datei:
            self.assertEqual(datei.read(), b"wichtig")

    def test_ungerade_masse(self):
        quelle = os.path.join(self.ordner, "ungerade.avi")
        subprocess.run([V._ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=101x75:r=25:d=0.4",
                        "-c:v", "ffv1", "-pix_fmt", "bgr0", quelle], check=True)
        V.video_bearbeiten(quelle, self.ziel, Bearbeitung(drehen=90, glaetten="leicht"))
        info, bilder = lies(self.ziel)
        self.assertEqual((len(bilder), bilder[0].shape, info.fps), (10, (100, 74, 3), 25))

    def test_streifen(self):
        beginn = time.monotonic()
        bilder = V.streifen(self.zahlen, 6, 48)
        self.assertLess(time.monotonic() - beginn, 5)
        self.assertEqual([b.size for b in bilder], [(64, 48)] * 6)
        gross = [nummer(np.asarray(b.resize((128, 96)))) for b in bilder]
        self.assertEqual(gross, sorted(gross))
        self.assertLess(abs(gross[0] - 7), 3)

    def test_ruhiger_teil(self):
        g, z = textur(), np.random.default_rng(8)

        def fahrt(muster):
            x = np.concatenate([[0], np.cumsum(muster)[:-1]])
            return [ansicht(g, 120 * np.sin(k / 120), 0) + z.normal(0, 2, (240, 320, 3)) for k in x]
        quelle = os.path.join(self.ordner, "fahrt.mp4")
        schreibe(quelle, fahrt([9] * 45 + [0.1] * 90 + [9] * 45))
        anfang, ende = V.ruhiger_teil(quelle)
        self.assertAlmostEqual(anfang, 1.5, delta=0.5)
        self.assertAlmostEqual(ende, 4.5, delta=0.5)
        for name, muster in (("ruhig", [0.1] * 100), ("bewegt", [9] * 100)):
            pfad = os.path.join(self.ordner, name + ".mp4")
            schreibe(pfad, fahrt(muster))
            self.assertIsNone(V.ruhiger_teil(pfad), name)


if __name__ == "__main__":
    unittest.main()
