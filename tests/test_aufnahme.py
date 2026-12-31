import io
import os
import random
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from unittest import mock

from PIL import Image

from endoskop import aufnahme


def jpeg(breite=320, hoehe=240, farbe=(200, 40, 40)):
    puffer = io.BytesIO()
    Image.new("RGB", (breite, hoehe), farbe).save(puffer, "JPEG", quality=90)
    return puffer.getvalue()


def pruefe(pfad):
    """Liest das ganze Video mit dem mitgelieferten ffmpeg -> (Eigenschaften, Dauer)"""
    lauf = subprocess.run([aufnahme.ffmpeg_pfad(), "-hide_banner", "-i", pfad, "-map", "0:v:0", "-fps_mode",
                           "passthrough", "-f", "null", "-"], stdin=subprocess.DEVNULL, capture_output=True,
                          creationflags=aufnahme.OHNE_FENSTER)
    text = lauf.stderr.decode("utf-8", "replace")
    assert lauf.returncode == 0 and "rror" not in text, text
    strom = re.search(r"Video: (\w+).*?, (yuv\w+).*?, (\d+)x(\d+)", text)
    stunden, minuten, sekunden = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text).groups()
    return ({"codec_name": strom[1], "pix_fmt": strom[2], "width": int(strom[3]), "height": int(strom[4]),
             "nb_read_frames": int(re.findall(r"frame=\s*(\d+)", text)[-1])},
            int(stunden) * 3600 + int(minuten) * 60 + float(sekunden))


def bildpunkt(pfad, zeit, x, y):
    roh = subprocess.run([aufnahme.ffmpeg_pfad(), "-v", "error", "-ss", str(zeit), "-i", pfad, "-frames:v", "1",
                          "-f", "image2pipe", "-c:v", "png", "-"],
                         capture_output=True, check=True).stdout
    return Image.open(io.BytesIO(roh)).convert("RGB").getpixel((x, y))


class Basis(unittest.TestCase):
    def setUp(self):
        ordner = tempfile.TemporaryDirectory()
        self.addCleanup(ordner.cleanup)
        self.ordner = os.path.join(ordner.name, "Mit Leerzeichen", "Endoskop")

    def aehnlich(self, ist, soll):
        self.assertTrue(all(abs(a - b) < 15 for a, b in zip(ist, soll)), f"{ist} statt {soll}")


class Dateinamen(Basis):
    def test_nie_ueberschreiben(self):
        jetzt = datetime(2026, 1, 2, 3, 4, 5)
        namen = [os.path.basename(aufnahme.neue_datei(self.ordner, ".jpg", jetzt)) for _ in range(3)]
        self.assertEqual(namen, ["Endoskop_2026-01-02_03-04-05.jpg",
                                 "Endoskop_2026-01-02_03-04-05_2.jpg",
                                 "Endoskop_2026-01-02_03-04-05_3.jpg"])


class Fotos(Basis):
    def test_original_unveraendert(self):
        daten = jpeg()
        with open(aufnahme.speichere_foto(daten, self.ordner), "rb") as datei:
            self.assertEqual(datei.read(), daten)

    def test_gedreht_und_gespiegelt(self):
        bild = Image.new("RGB", (64, 32), (0, 0, 255))
        bild.paste((255, 0, 0), (0, 0, 32, 16))          # rot oben links
        puffer = io.BytesIO()
        bild.save(puffer, "JPEG", quality=95)
        gedreht = Image.open(aufnahme.speichere_foto(puffer.getvalue(), self.ordner, 90))
        self.assertEqual(gedreht.size, (32, 64))
        self.aehnlich(gedreht.getpixel((26, 6)), (255, 0, 0))
        beides = Image.open(aufnahme.speichere_foto(puffer.getvalue(), self.ordner, 90, True))
        self.aehnlich(beides.getpixel((5, 6)), (255, 0, 0))

    def test_kaputtes_bild_hinterlaesst_keine_datei(self):
        with self.assertRaises(aufnahme.AufnahmeFehler):
            aufnahme.speichere_foto(b"kein jpeg", self.ordner, 90)
        self.assertFalse(os.path.exists(self.ordner) and os.listdir(self.ordner))


class Videos(Basis):
    def starte(self, **optionen):
        lauf = aufnahme.Aufnahme(self.ordner, **optionen)
        self.addCleanup(lauf.stopp)
        return lauf

    def test_dauer_bei_unregelmaessigen_bildern_und_pause(self):
        zufall = random.Random(1)
        lauf = self.starte()
        beginn = time.monotonic()
        lauf.bild(jpeg(farbe=(200, 40, 40)))
        while time.monotonic() - beginn < 1.5:
            time.sleep(zufall.choice((0.005, 0.02, 0.15, 0.3)))
            lauf.bild(jpeg(farbe=(200, 40, 40)))
        time.sleep(1.5)
        umschlag = time.monotonic() - beginn
        lauf.bild(jpeg(farbe=(40, 40, 200)))
        time.sleep(1.0)
        echt = time.monotonic() - beginn
        lauf.stopp()
        self.assertTrue(lauf.warten(60))
        self.assertIsNone(lauf.fehler)
        strom, dauer = pruefe(lauf.pfad)
        self.assertAlmostEqual(dauer, echt, delta=0.15)
        self.assertEqual((strom["codec_name"], strom["pix_fmt"]), ("h264", "yuv420p"))
        self.aehnlich(bildpunkt(lauf.pfad, umschlag - 0.3, 100, 100), (200, 40, 40))
        self.aehnlich(bildpunkt(lauf.pfad, umschlag + 0.3, 100, 100), (40, 40, 200))

    def test_aufloesungswechsel_drehung_und_kaputtes_bild(self):
        lauf = self.starte()
        beginn = time.monotonic()
        lauf.bild(jpeg(320, 240))
        time.sleep(0.5)
        umschlag = time.monotonic() - beginn
        lauf.bild(jpeg(640, 360, (40, 160, 40)))
        time.sleep(0.5)
        lauf.bild(b"\xff\xd8 kaputt")
        time.sleep(0.2)
        lauf.bild(jpeg(320, 240), 90, True)
        time.sleep(0.5)
        echt = time.monotonic() - beginn
        lauf.stopp()
        self.assertTrue(lauf.warten(60))
        self.assertIsNone(lauf.fehler)
        strom, dauer = pruefe(lauf.pfad)
        self.assertAlmostEqual(dauer, lauf.dauer, delta=0.06)
        self.assertAlmostEqual(dauer, echt, delta=0.1)
        self.aehnlich(bildpunkt(lauf.pfad, umschlag + 0.3, 160, 5), (0, 0, 0))
        self.aehnlich(bildpunkt(lauf.pfad, umschlag + 0.3, 160, 120), (40, 160, 40))

    def test_vorschau_mit_dauer(self):
        lauf = self.starte()
        lauf.bild(jpeg())
        time.sleep(1.2)
        lauf.stopp()
        self.assertTrue(lauf.warten(60))
        bild, dauer = aufnahme.video_vorschau(lauf.pfad, 160)
        self.assertEqual(bild.size, (160, 120))
        self.assertAlmostEqual(dauer, lauf.dauer, delta=0.06)

    def test_vorschau_kaputte_datei(self):
        os.makedirs(self.ordner)
        pfad = os.path.join(self.ordner, "kaputt.mp4")
        with open(pfad, "wb") as datei:
            datei.write(b"kein Video")
        self.assertEqual(aufnahme.video_vorschau(pfad), (None, None))

    def test_dauer_stimmt_auch_auf_langsamem_rechner(self):
        starten = aufnahme.subprocess.Popen

        def langsam(*argumente, **optionen):
            time.sleep(0.8)
            return starten(*argumente, **optionen)
        einpassen = aufnahme._einpassen

        def zaeh(*argumente):
            time.sleep(0.15)
            return einpassen(*argumente)
        with mock.patch.object(aufnahme.subprocess, "Popen", langsam), \
                mock.patch.object(aufnahme, "_einpassen", zaeh):
            lauf = self.starte()
            beginn = time.monotonic()
            for _ in range(12):
                lauf.bild(jpeg())
                time.sleep(0.1)
            echt = time.monotonic() - beginn
            lauf.stopp()
            self.assertTrue(lauf.warten(60))
        self.assertIsNone(lauf.fehler)
        self.assertAlmostEqual(pruefe(lauf.pfad)[1], lauf.dauer, delta=0.06)
        self.assertAlmostEqual(lauf.dauer, echt, delta=0.05)

    def test_stopp_waehrend_ffmpeg_noch_startet(self):
        starten = aufnahme.subprocess.Popen

        def langsam(*argumente, **optionen):
            time.sleep(1.0)
            return starten(*argumente, **optionen)
        with mock.patch.object(aufnahme.subprocess, "Popen", langsam):
            lauf = self.starte()
            lauf.bild(jpeg())
            time.sleep(0.4)
            lauf.stopp()
            self.assertTrue(lauf.warten(60))
        self.assertIsNone(lauf.fehler)
        self.assertLess(lauf.dauer, 0.6)
        self.assertAlmostEqual(pruefe(lauf.pfad)[1], lauf.dauer, delta=0.06)

    def test_ungerade_groesse(self):
        lauf = self.starte()
        lauf.bild(jpeg(321, 241))
        time.sleep(0.3)
        lauf.stopp()
        self.assertTrue(lauf.warten(60))
        self.assertIsNone(lauf.fehler)
        strom, _ = pruefe(lauf.pfad)
        self.assertEqual((strom["width"], strom["height"]), (320, 240))

    def test_bild_blockiert_nicht(self):
        lauf = self.starte()
        gross = jpeg(1600, 1200)
        laengste = 0
        for _ in range(60):
            vorher = time.monotonic()
            lauf.bild(gross)
            laengste = max(laengste, time.monotonic() - vorher)
            time.sleep(0.01)
        lauf.stopp()
        self.assertTrue(lauf.warten(60))
        self.assertIsNone(lauf.fehler)
        self.assertLess(laengste, 0.05)

    def test_verbindung_weg_beendet_mit_gueltiger_datei(self):
        with mock.patch.object(aufnahme, "OHNE_BILD_ENDE", 0.7):
            fertig = []
            lauf = self.starte(on_ende=fertig.append)
            lauf.bild(jpeg())
            self.assertTrue(lauf.warten(60))
        self.assertEqual(fertig, [lauf])
        self.assertIsNone(lauf.fehler)
        self.assertIn("kein Bild", lauf.hinweis)
        self.assertAlmostEqual(pruefe(lauf.pfad)[1], lauf.dauer, delta=0.06)
        self.assertGreaterEqual(lauf.dauer, 0.7)

    def test_ohne_bild_keine_datei(self):
        lauf = self.starte()
        lauf.stopp()
        self.assertTrue(lauf.warten(5))
        self.assertIn("kein Bild", lauf.fehler)
        self.assertEqual(os.listdir(self.ordner), [])

    @unittest.skipIf(sys.platform == "win32", "Attrappe ist ein Shell-Skript")
    def test_ffmpeg_fehler_wird_gemeldet(self):
        falsch = os.path.join(os.path.dirname(os.path.dirname(self.ordner)), "ffmpeg-falsch")
        with open(falsch, "w") as datei:
            datei.write("#!/bin/sh\necho 'Encoder kaputt' >&2\nexit 1\n")
        os.chmod(falsch, os.stat(falsch).st_mode | stat.S_IXUSR)
        lauf = self.starte(ffmpeg=falsch)
        lauf.bild(jpeg())
        self.assertTrue(lauf.warten(10))
        self.assertIn("Encoder kaputt", lauf.fehler)
        self.assertEqual(os.listdir(self.ordner), [])

    def test_ffmpeg_fehlt(self):
        with self.assertRaisesRegex(aufnahme.AufnahmeFehler, "fehlt das Programm ffmpeg"):
            self.starte(ffmpeg="gibt-es-nicht")


if __name__ == "__main__":
    unittest.main()
