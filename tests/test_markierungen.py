import json
import os
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

from endoskop import markierungen as mk
from endoskop.aufnahme import umformen
from endoskop.markierungen import Lage, Markierung

TEXTE = ["Riss", "Korrosion an der Schweißnaht", "Öl", "Kratzer", "Loses Blättchen am Auslass", "Dichtung",
         "Grünspan", "Späne", "Prüfen!", "Donaudampfschifffahrtsgesellschaftskapitänsmütze"]


def kreis(x, y, r=0.05, text="", farbe=0, **mehr):
    m = Markierung.neu("kreis", [(x, y), (x + r, y)], text, farbe)
    for name, wert in mehr.items():
        setattr(m, name, wert)
    return m


def schwerpunkt(bild, leer):
    """Mitte der veränderten Bildpunkte"""
    ys, xs = np.nonzero(np.abs(np.asarray(bild, int) - np.asarray(leer, int)).sum(2) > 60)
    return xs.mean(), ys.mean()


class Zeichnen(unittest.TestCase):
    def setUp(self):
        self.leer = Image.new("RGB", (640, 480), (40, 45, 50))

    def schilder(self, bild, marken, **mehr):
        """Zeichnet und liefert die Rechtecke der Schilder."""
        gesetzt = []
        echt = mk._einsetzen

        def merken(feld, schild, x, y, deck):
            gesetzt.append((x, y, schild[1].shape[1], schild[1].shape[0]))
            echt(feld, schild, x, y, deck)
        with mock.patch.object(mk, "_einsetzen", merken):
            mk.zeichnen(bild, marken, **mehr)
        return gesetzt

    def test_original_bleibt_unveraendert(self):
        vorher = self.leer.tobytes()
        neu = mk.zeichnen(self.leer, [kreis(0.5, 0.5, text="Öl")])
        self.assertEqual(self.leer.tobytes(), vorher)
        self.assertNotEqual(neu.tobytes(), vorher)
        self.assertEqual((neu.size, neu.mode), ((640, 480), "RGB"))

    def test_kreis_ist_rund_und_trifft(self):
        m = kreis(0.4, 0.6, 0.1)
        self.assertTrue(np.allclose(schwerpunkt(mk.zeichnen(self.leer, [m]), self.leer), (256, 288), atol=0.7))
        u = mk.umriss(m, (640, 480))
        self.assertTrue(np.allclose(np.hypot(*(u - (256, 288)).T), 64))

    def test_ellipse(self):
        u = mk.umriss(Markierung.neu("kreis", [(0.5, 0.5), (0.7, 0.5), (0.5, 0.6)]), (640, 480))
        self.assertTrue(np.allclose(np.ptp(u, axis=0), (256, 96), atol=0.5))

    def test_schilder_im_bild_und_ohne_ueberlappung(self):
        zufall = np.random.default_rng(5)
        gross = Image.new("RGB", (1600, 1200))
        for bild in (self.leer, gross, self.leer.transpose(Image.Transpose.ROTATE_90)):
            for _ in range(3):
                orte = zufall.uniform(0, 1, (10, 2))
                marken = [kreis(x, y, 0.04, t, i) for i, ((x, y), t) in enumerate(zip(orte, TEXTE))]
                r = self.schilder(bild, marken)
                self.assertEqual(len(r), 10)
                for i, (x, y, b, h) in enumerate(r):
                    self.assertTrue(x >= 0 and y >= 0 and x + b <= bild.width and y + h <= bild.height)
                    for x2, y2, b2, h2 in r[:i]:
                        self.assertFalse(x < x2 + b2 and x2 < x + b and y < y2 + h2 and y2 < y + h)

    def test_schild_verdeckt_die_stelle_nicht(self):
        (x, y, b, h), = self.schilder(self.leer, [kreis(0.5, 0.5, 0.1, "Kalk am Ventil")])
        self.assertFalse(x < 384 and x + b > 256 and y < 304 and y + h > 176)

    def test_text_umbrechen_und_kuerzen(self):
        schrift = mk._schrift(17)
        for text in ("lang " * 60, "x" * 400, TEXTE[-1], "ä"):
            zeilen = mk._umbrechen(text, schrift, 180, 2)
            self.assertLessEqual(len(zeilen), 2)
            self.assertTrue(all(schrift.getlength(z) <= 180 for z in zeilen))
        self.assertTrue(mk._umbrechen("lang " * 60, schrift, 180, 2)[-1].endswith("…"))

    def test_ohne_schriftdateien(self):
        mk._schrift.cache_clear()
        mk._schild.cache_clear()
        try:
            with mock.patch.object(mk.sys, "_MEIPASS", "/gibt/es/nicht", create=True):
                mk.zeichnen(self.leer, [kreis(0.5, 0.5, text="Prüfen")])
        finally:
            mk._schrift.cache_clear()
            mk._schild.cache_clear()

    def test_ausrichtung_erst_drehen_dann_spiegeln(self):
        """Markieren und dann umformen trifft dieselbe Stelle wie umformen und dann markieren."""
        m = Markierung.neu("frei", [(0.1, 0.2), (0.3, 0.25), (0.15, 0.4)])
        lage = Lage(0.35, 0.4, 1.3, 25.0)
        for lagen in (None, {m.id: lage}):
            fertig = mk.zeichnen(self.leer, [m], lagen)
            for drehung in (0, 90, 180, 270):
                for spiegeln in (False, True):
                    gedreht = umformen(self.leer, drehung, spiegeln)
                    ist = mk.zeichnen(gedreht, [m], lagen, (drehung, spiegeln))
                    soll = umformen(fertig, drehung, spiegeln)
                    self.assertTrue(np.allclose(schwerpunkt(ist, gedreht), schwerpunkt(soll, gedreht), atol=1.2),
                                    (drehung, spiegeln))
        # 90 Grad und gespiegelt: oben links bleibt oben links. Andersherum läge es unten rechts.
        self.assertTrue(np.allclose(mk.ausrichten([(0.1, 0.2)], (90, True)), [(0.2, 0.1)]))

    def test_zurueckrechnen(self):
        p = np.array([(0.1, 0.2), (0.7, 0.4)])
        for drehung in (0, 90, 180, 270):
            for spiegeln in (False, True):
                a = (drehung, spiegeln)
                self.assertTrue(np.allclose(mk.zurueckrechnen(mk.ausrichten(p, a), a), p))

    def test_schrift_bleibt_aufrecht(self):
        flach = self.schilder(self.leer, [kreis(0.5, 0.5, text="Korrosion")])[0]
        quer = self.schilder(umformen(self.leer, 90), [kreis(0.5, 0.5, text="Korrosion")], ausrichtung=(90, False))[0]
        self.assertEqual(flach[2:], quer[2:])

    def test_unsichtbares_wird_nicht_gezeichnet(self):
        m = kreis(0.5, 0.5, text="weg")
        for lagen in ({}, {m.id: Lage(0.5, 0.5, sichtbar=False)}, {m.id: Lage(0.5, 0.5, deckkraft=0.0)}):
            self.assertEqual(mk.zeichnen(self.leer, [m], lagen).tobytes(), self.leer.tobytes())

    def test_ausserhalb_und_sonderfaelle(self):
        marken = [kreis(3, 3, text="fern"), Markierung.neu("punkt", [(1, 1)], "Ecke"), kreis(0.5, 0.5, 2, "riesig"),
                  Markierung.neu("frei", [(0.5, 0.5)] * 3, "leer")]
        mk.zeichnen(self.leer, marken)
        mk.zeichnen(Image.new("L", (40, 30)), marken)

    def test_farben(self):
        self.assertEqual(len(mk.FARBEN), 10)
        self.assertEqual(len({f for _, f in mk.FARBEN}), 10)

    def test_videozeichner(self):
        m = kreis(0.5, 0.5, text="Riss")
        spuren = mock.Mock()
        spuren.lagen = lambda zeit, marken=None: {m.id: Lage(0.4 + zeit / 5, 0.5)}
        zeichner = mk.videozeichner([m], spuren)
        feld = np.full((480, 640, 3), 40, np.uint8)
        feld.setflags(write=False)
        orte = []
        for i in range(10):
            with mock.patch.object(mk, "_einsetzen", lambda f, s, x, y, d: orte.append((x, y))):
                aus = zeichner(feld, i / 30)
            self.assertIsInstance(aus, np.ndarray)
            self.assertEqual(aus.shape, feld.shape)
        # Das Schild wandert ruhig mit, statt zu springen.
        self.assertTrue(np.allclose(np.diff([x for x, _ in orte]), 640 / 150, atol=0.1))
        self.assertIsInstance(zeichner(Image.new("RGB", (480, 640)), 0.5, ausrichtung=(90, True)), Image.Image)


class Dateien(unittest.TestCase):
    def setUp(self):
        self.ordner = tempfile.TemporaryDirectory()
        self.addCleanup(self.ordner.cleanup)
        self.foto = os.path.join(self.ordner.name, "Endoskop ä.jpg")
        Image.new("RGB", (640, 480), (90, 90, 90)).save(self.foto)
        self.marken = [kreis(0.3, 0.4, text="Öl „undicht“", farbe=3, zeit=1.5, von=0.5, bis=4.0),
                       Markierung.neu("frei", [(0, 0), (0.1, 0), (0.1, 0.1)]), Markierung.neu("punkt", [(1, 1)])]
        self.marken[0].korrigieren(2.5, [(0.5, 0.5), (0.6, 0.5)])

    def test_hin_und_zurueck(self):
        mk.speichern(self.foto, self.marken)
        self.assertEqual(mk.laden(self.foto), self.marken)
        self.assertEqual(os.listdir(os.path.join(self.ordner.name, mk.ORDNER)), ["Endoskop ä.jpg.json"])
        mk.speichern(self.foto, [])
        self.assertEqual(mk.laden(self.foto), [])
        self.assertEqual(os.listdir(self.ordner.name), ["Endoskop ä.jpg"])

    def test_beschaedigt(self):
        pfad = mk.beidatei(self.foto)
        os.mkdir(os.path.dirname(pfad))
        for inhalt in (b"", b"{", b"\xff\xfe\x00", b"[]", b'{"markierungen": 3}', b"null", b"[" * 100000):
            with open(pfad, "wb") as datei:
                datei.write(inhalt)
            self.assertEqual(mk.laden(self.foto), [])
            with open(pfad + ".defekt", "rb") as datei:
                self.assertEqual(datei.read(), inhalt)

    def test_heile_eintraege_ueberleben(self):
        mk.speichern(self.foto, self.marken)
        pfad = mk.beidatei(self.foto)
        with open(pfad, encoding="utf-8") as datei:
            daten = json.load(datei)
        daten["markierungen"][1]["punkte"] = [[0, "x"]]
        daten["markierungen"].append({"id": "a", "art": "stern"})
        daten["markierungen"].append({"id": "b", "art": "punkt", "punkte": [[float("nan"), 0]]})
        with open(pfad, "w", encoding="utf-8") as datei:
            json.dump(daten, datei)
        self.assertEqual(mk.laden(self.foto), [self.marken[0], self.marken[2]])

    def test_fehlschlag_laesst_alte_datei_stehen(self):
        mk.speichern(self.foto, self.marken[:1])
        with mock.patch.object(mk.os, "replace", side_effect=OSError("voll")):
            with self.assertRaises(mk.MarkierungsFehler):
                mk.speichern(self.foto, self.marken)
        self.assertEqual(mk.laden(self.foto), self.marken[:1])
        self.assertEqual(len(os.listdir(os.path.dirname(mk.beidatei(self.foto)))), 1)

    def test_ungueltiges_und_zu_viele(self):
        for marken in ([kreis(0.5, 0.5)] * 11, [kreis(float("nan"), 0)], [Markierung("x", "kreis", [(0, 0)])]):
            with self.assertRaises(mk.MarkierungsFehler):
                mk.speichern(self.foto, marken)
        self.assertFalse(os.path.exists(mk.beidatei(self.foto)))

    def test_foto_exportieren(self):
        with open(self.foto, "rb") as datei:
            vorher = datei.read()
        for name in ("neu.jpg", "neu.png"):
            ziel = os.path.join(self.ordner.name, name)
            mk.foto_exportieren(self.foto, ziel, self.marken)
            with Image.open(ziel) as bild:
                self.assertEqual(bild.size, (640, 480))
                self.assertGreater(np.ptp(np.asarray(bild)), 50)
        for ziel in (self.foto, os.path.join(self.ordner.name, "neu.xyz"), "/gibt/es/nicht.jpg"):
            with self.assertRaises(mk.MarkierungsFehler):
                mk.foto_exportieren(self.foto, ziel, self.marken)
        with open(self.foto, "rb") as datei:
            self.assertEqual(datei.read(), vorher)


if __name__ == "__main__":
    unittest.main()
