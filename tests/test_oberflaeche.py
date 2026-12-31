"""Oberfläche mit nachgemachtem WLAN; das echte WLAN und die Kamera bleiben unberührt."""
import io
import os
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
except ImportError as fehler:
    raise unittest.SkipTest(f"PySide6 fehlt: {fehler}")

from PIL import Image

from endoskop import app as app_modul
from endoskop import aufnahme, galerie, wlan
from endoskop.guete import Bildtakt, Signalguete
from endoskop.kamera import Testkamera


class Waechter:
    def __init__(self, ssid, passwort, on_status):
        self.netz, self.ssid, self.on_status = Waechter.netz, ssid, on_status

    def start(self):
        self.netz.ablauf.append("Wächter an")
        self.netz.waechter = self

    def stop(self):
        self.netz.ablauf.append("Wächter aus")


class Netz:
    def __init__(self):
        self.ablauf, self.aktiv, self.fehler, self.kabel, self.erreichbar = [], "heim", None, True, False
        self.dauer, self.signal = 0.05, 72

    def verbinden(self, ssid, _passwort):
        self.ablauf.append("verbinden")
        time.sleep(self.dauer)
        if self.fehler:
            raise wlan.WlanFehler(self.fehler)
        self.aktiv = "kamera"
        return "wlan0"

    def trennen(self, vorherige=None):
        self.ablauf.append(f"trennen {vorherige}")
        self.aktiv = vorherige


class Basis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app_modul.programm()

    def setUp(self):
        ordner = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(ordner.cleanup)
        self.ordner = ordner.name
        self.fotos, self.videos = os.path.join(self.ordner, "F"), os.path.join(self.ordner, "V")
        self.netz = Waechter.netz = Netz()
        self.dialoge, self.antworten = [], []
        test = self

        def waehlen(dialog):
            test.dialoge.append(dialog.windowTitle())
            return test.antworten.pop(0) if test.antworten else -1
        for ziel, name, ersatz in (
                (wlan, "verbinden", self.netz.verbinden), (wlan, "trennen", self.netz.trennen),
                (wlan, "aktive_verbindung", lambda: self.netz.aktiv), (wlan, "Waechter", Waechter),
                (wlan, "aufraeumen", lambda: self.netz.ablauf.append("aufräumen")),
                (wlan, "netze", lambda: [("Werkstatt", 80)]),
                (wlan, "internet_ueber_kabel", lambda: self.netz.kabel),
                (app_modul.kamera_modul, "erreichbar", lambda *_, **__: self.netz.erreichbar),
                (app_modul.kamera_modul, "Kamera", Testkamera),
                (wlan, "signalstaerke", lambda *_: self.netz.signal),
                (app_modul.Dialog, "waehlen", waehlen)):
            ersetzt = mock.patch.object(ziel, name, ersatz)
            ersetzt.start()
            self.addCleanup(ersetzt.stop)

    def fenster(self, **optionen):
        neu = app_modul.Fenster(foto_ordner=self.fotos, video_ordner=self.videos,
                                einstellungen=os.path.join(self.ordner, "e.ini"), **optionen)
        neu.show()
        self.addCleanup(self.schliessen, neu)
        self.warte(lambda: not any(f.is_alive() for f in neu.bote.faeden))
        self.app.processEvents()
        return neu

    def schliessen(self, fenster):
        fenster.close()
        self.warte(lambda: fenster.fertig)

    def warte(self, bedingung, sekunden=15):
        ende = time.monotonic() + sekunden
        while not bedingung():
            self.assertLess(time.monotonic(), ende, "Zeit abgelaufen")
            self.app.processEvents()
            time.sleep(0.005)


class Verbindung(Basis):
    def test_verbinden_und_trennen(self):
        f = self.fenster()
        self.assertEqual(self.netz.ablauf, ["aufräumen"])
        f.verbinden()
        self.warte(lambda: f.bild_da)
        self.assertEqual("Verbunden, 640x480", f.schild.text)
        self.assertEqual(f.k_foto.leds, "an")
        f.trennen()
        self.warte(lambda: f.zustand == "getrennt")
        self.assertEqual(self.netz.ablauf, ["aufräumen", "verbinden", "Wächter an", "Wächter aus", "trennen heim"])

    def test_schon_im_kamera_wlan(self):
        self.netz.erreichbar, self.netz.aktiv = True, "kamera"
        f = self.fenster()
        f.verbinden()
        self.warte(lambda: f.bild_da)
        self.schliessen(f)
        self.assertEqual(self.netz.ablauf, ["aufräumen"])

    def test_testmodus_laesst_wlan_in_ruhe(self):
        f = self.fenster(test=True)
        f.verbinden()
        self.warte(lambda: f.bild_da)
        self.schliessen(f)
        self.assertEqual(self.netz.ablauf, [])

    def test_waechter_meldungen(self):
        f = self.fenster()
        f.verbinden()
        self.warte(lambda: f.bild_da)
        self.netz.waechter.on_status("verloren", "WLAN verloren")
        self.warte(lambda: f.schild.text == "WLAN verloren")
        self.netz.waechter.on_status("wiederverbunden", "WLAN wieder da")
        self.warte(lambda: f.schild.text == "WLAN wieder da")
        self.assertEqual(self.dialoge, [])

    def test_fehler_dann_von_hand(self):
        self.netz.fehler, self.antworten = "Nicht zu sehen.", [1]
        f = self.fenster()
        f.verbinden()
        self.warte(lambda: f.bild_da)
        self.assertEqual(self.dialoge, ["Das Verbinden hat nicht geklappt"])
        self.assertNotIn("Wächter an", self.netz.ablauf)

    def test_internet_hinweis(self):
        self.netz.kabel = False
        f = self.fenster()
        self.assertIn("kein Internet", f.start.internet.text())
        f.verbinden()                  # Abbruch
        self.warte(lambda: f.zustand == "getrennt")
        self.assertNotIn("verbinden", self.netz.ablauf)
        self.antworten = [0]
        f.verbinden()
        self.warte(lambda: f.bild_da)
        self.assertEqual(self.dialoge, ["Kurz ohne Internet"] * 2)
        f.trennen()
        self.warte(lambda: f.zustand == "getrennt")
        f.verbinden()                  # in derselben Sitzung nicht noch einmal fragen
        self.warte(lambda: f.bild_da)
        self.assertEqual(len(self.dialoge), 2)

    def test_schliessen_beim_verbinden(self):
        self.netz.dauer = 0.5
        f = self.fenster()
        f.verbinden()
        self.warte(lambda: "verbinden" in self.netz.ablauf)
        self.schliessen(f)
        self.assertEqual(self.netz.aktiv, "heim")
        self.assertEqual(self.netz.ablauf[-2:], ["Wächter aus", "trennen heim"])

    def test_leertaste_und_schliessen_bei_aufnahme(self):
        f = self.fenster()
        f.verbinden()
        self.warte(lambda: f.bild_da)
        QTest.keyClick(f, Qt.Key.Key_Space)
        self.warte(lambda: f.kurz_text == "Foto gespeichert")
        self.assertEqual(len(os.listdir(self.fotos)), 1)
        QTest.keyClick(f, Qt.Key.Key_R)
        lauf = f.aufnahme
        self.warte(lambda: lauf.dauer > 0.5)
        self.schliessen(f)
        self.assertIsNone(lauf.fehler)
        self.assertGreater(aufnahme.video_vorschau(lauf.pfad)[1], 0.4)


    def test_signalanzeige_nie_in_foto_oder_video(self):
        bild = Image.effect_mandelbrot((640, 480), (-2, -1.2, 1, 1.2), 60).convert("RGB")
        puffer = io.BytesIO()
        bild.save(puffer, "JPEG", quality=90)
        jpeg = puffer.getvalue()
        roh = Image.open(io.BytesIO(jpeg)).convert("RGB").tobytes()

        class FesteKamera(Testkamera):
            def _lauf(self, stopp, status, on_bild):
                status("verbunden", "")
                while not stopp.is_set():
                    on_bild(jpeg)
                    stopp.wait(0.05)
        einpassen, bilder = aufnahme._einpassen, set()

        def merken(*argumente):
            ergebnis = einpassen(*argumente)
            bilder.add(ergebnis.tobytes())
            return ergebnis
        videos = []
        with mock.patch.object(app_modul.kamera_modul, "Kamera", FesteKamera), \
                mock.patch.object(aufnahme, "_einpassen", merken):
            for signal in (12, None):
                self.netz.signal = signal
                f = self.fenster()
                f.verbinden()
                self.warte(lambda: f.bild_da and f.schild.stufe == (1 if signal else 0))
                self.assertEqual(f.schild.warnung, "WLAN schwach" if signal else "")
                self.assertTrue(f.schild.isVisible())
                f.foto()
                self.warte(lambda: f.kurz_text == "Foto gespeichert")
                f.aufnahme_umschalten()
                lauf = f.aufnahme
                self.warte(lambda: lauf.dauer > 0.6)
                self.schliessen(f)
                self.assertIsNone(lauf.fehler)
                videos.append(lauf.pfad)
        fotos = [open(os.path.join(self.fotos, name), "rb") for name in os.listdir(self.fotos)]
        for datei in fotos:
            with datei:
                self.assertEqual(datei.read(), jpeg)
        self.assertEqual(len(fotos), 2)
        self.assertEqual(bilder, {roh})     # genau das Kamerabild ging an ffmpeg
        erste = [aufnahme.video_vorschau(pfad)[0].tobytes() for pfad in videos]
        self.assertEqual(erste[0], erste[1])

    def test_signal_verschwindet_nach_trennen(self):
        f = self.fenster()
        f.verbinden()
        self.warte(lambda: f.schild.stufe == 3)
        self.assertEqual(f.schild.toolTip(), "WLAN gut, 72 %")
        f.trennen()
        self.warte(lambda: f.zustand == "getrennt")
        self.assertFalse(f.schild.isVisible())


class Figuren(Basis):
    def test_figur_oder_ersatz(self):
        from PySide6.QtGui import QImage, QPainter
        from endoskop import stil

        def farben(name, farbe=stil.KREIDE):
            bild = QImage(40, 40, QImage.Format.Format_ARGB32)
            bild.fill(0)
            maler = QPainter(bild)
            stil.male_figur(maler, name, bild.rect(), farbe)
            maler.end()
            return {bild.pixelColor(x, y).name() for x in range(40) for y in range(40)
                    if bild.pixelColor(x, y).alpha() == 255}
        with tempfile.TemporaryDirectory() as ordner, mock.patch.object(stil, "DATEN", ordner):
            for unter in ("figuren", "symbole"):
                os.mkdir(os.path.join(ordner, unter))
            kopf = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
            with open(os.path.join(ordner, "figuren", "foto-klein.svg"), "w") as datei:
                datei.write(kopf + '<rect width="5" height="10" fill="#EDF4F2"/>'
                                   '<rect x="5" width="5" height="10" fill="#7CC5BD"/></svg>')
            for symbol in ("foto", "wlan"):
                with open(os.path.join(ordner, "symbole", symbol + ".svg"), "w") as datei:
                    datei.write(kopf + '<rect width="10" height="10" fill="#fff"/></svg>')
            for speicher in (stil._figur_datei, stil._svg, stil._zeichner):
                speicher.cache_clear()
                self.addCleanup(speicher.cache_clear)
            self.assertEqual(farben("foto"), {"#edf4f2", "#7cc5bd"})
            self.assertEqual(farben("foto", stil.TIEF), {stil.TIEF.lower()})   # keine dunkle Fassung
            self.assertEqual(farben("verbinden"), {stil.KREIDE.lower()})


class Guete(unittest.TestCase):
    def test_flackert_nicht_an_der_grenze(self):
        guete = Signalguete()
        guete.neu(52)
        stufen = []
        for wert in (48, 53, 47, 52, 49, 54, 47):
            guete.neu(wert)
            stufen.append(guete.stufe)
        self.assertEqual(set(stufen), {3})
        for _ in range(12):
            guete.neu(20)
        self.assertEqual((guete.stufe, guete.text), (1, "WLAN schwach, 20 %"))
        guete.neu(None)
        self.assertEqual((guete.stufe, guete.text), (0, ""))

    def test_bild_stockt_gegen_ueblichen_takt(self):
        for takt in (1 / 17, 1 / 5):
            bilder, zeit = Bildtakt(), 100.0
            for _ in range(200):
                zeit += takt
                bilder.bild(zeit)
                self.assertFalse(bilder.stockt(zeit))
            self.assertFalse(bilder.stockt(zeit + 0.5))
            self.assertTrue(bilder.stockt(zeit + 1.1))
            for _ in range(15):        # nur noch ein Drittel der üblichen Rate
                zeit += takt * 3
                bilder.bild(zeit)
            self.assertTrue(bilder.stockt(zeit))
            for _ in range(60):
                zeit += takt
                bilder.bild(zeit)
            self.assertFalse(bilder.stockt(zeit))


class GalerieTest(Basis):
    def setUp(self):
        super().setUp()
        self.bild("Endoskop_2026-12-30_09-05-00.jpg", 100)
        os.makedirs(self.videos)
        lauf = aufnahme.Aufnahme(self.videos)
        for ton in range(12):
            puffer = io.BytesIO()
            Image.new("RGB", (320, 240), (20 * ton, 80, 80)).save(puffer, "JPEG")
            lauf.bild(puffer.getvalue())
            time.sleep(0.1)
        lauf.stopp()
        lauf.warten()
        self.video = os.path.join(self.videos, "Endoskop_2026-12-31_13-16-00.mp4")
        os.rename(lauf.pfad, self.video)
        os.utime(self.video, (200, 200))
        self.bild("Endoskop_2026-12-31_14-00-00.jpg", 300)
        self.f = self.fenster(test=True)
        self.f.zeige_galerie()
        self.g = self.f.galerie

    def bild(self, name, zeit):
        os.makedirs(self.fotos, exist_ok=True)
        pfad = os.path.join(self.fotos, name)
        Image.new("RGB", (640, 480), (90, 60, 50)).save(pfad)
        os.utime(pfad, (zeit, zeit))

    def test_reihenfolge_filter_und_kennzeichen(self):
        raster = self.g.raster
        self.assertEqual([raster.item(z).data(galerie.DATUM) for z in range(3)],
                         ["31.12.2026, 14:00", "31.12.2026, 13:16", "30.12.2026, 09:05"])
        self.assertEqual([raster.item(z).data(galerie.VIDEO) for z in range(3)], [False, True, False])
        self.warte(lambda: raster.item(1).data(galerie.DAUER) is not None)
        self.assertAlmostEqual(raster.item(1).data(galerie.DAUER), 1.2, delta=0.2)
        self.g.filtern("video")
        self.assertEqual(self.g.dateien, [self.video])
        self.g.filtern("foto")
        self.assertEqual(raster.count(), 2)

    def test_video_im_programm(self):
        self.g.raster.setCurrentRow(1)
        QTest.keyClick(self.f, Qt.Key.Key_Return)
        betrachter = self.g.betrachter
        self.warte(lambda: betrachter.bilder_gezeigt > 3)
        self.warte(lambda: betrachter.leiste.maximum() > 1000)
        self.assertTrue(betrachter.leiste.isVisible())
        QTest.keyClick(self.f, Qt.Key.Key_Space)
        self.warte(lambda: betrachter.player.playbackState() == betrachter.player.PlaybackState.PausedState)
        vorher = betrachter.bilder_gezeigt
        QTest.mouseClick(betrachter.leiste, Qt.MouseButton.LeftButton,
                         pos=betrachter.leiste.rect().center())
        self.warte(lambda: abs(betrachter.player.position() - 600) < 120 and betrachter.bilder_gezeigt > vorher)
        QTest.keyClick(self.f, Qt.Key.Key_Space)      # bis zum Ende, danach wieder springen
        self.warte(lambda: betrachter.player.playbackState() == betrachter.player.PlaybackState.StoppedState)
        vorher = betrachter.bilder_gezeigt
        QTest.mouseClick(betrachter.leiste, Qt.MouseButton.LeftButton,
                         pos=betrachter.leiste.rect().center())
        self.warte(lambda: betrachter.bilder_gezeigt > vorher and abs(betrachter.player.position() - 600) < 120)
        QTest.keyClick(self.f, Qt.Key.Key_Right)
        self.assertEqual(betrachter.position, 2)
        self.assertFalse(betrachter.leiste.isVisible())
        QTest.keyClick(self.f, Qt.Key.Key_Escape)
        self.assertFalse(self.g.im_betrachter)

    def test_kaputtes_video_bietet_anderes_programm(self):
        with open(self.video, "wb") as datei:
            datei.write(b"kein Video")
        self.g.raster.setCurrentRow(1)
        self.g.oeffne_auswahl()
        self.warte(lambda: self.g.betrachter.k_extern.isVisible())
        self.assertIn("anderen Programm", self.g.betrachter.flaeche.text)

    def test_loeschen_nur_nach_bestaetigung(self):
        self.g.raster.setCurrentRow(1)
        self.g.oeffne_auswahl()

        class Datei:
            def __init__(self, pfad):
                self.pfad = pfad

            def moveToTrash(self):
                os.unlink(self.pfad)
                return True
        with mock.patch.object(galerie, "QFile", Datei):
            self.antworten = [-1, 0]
            self.g.betrachter.loeschen()
            self.assertTrue(os.path.exists(self.video))
            self.g.betrachter.loeschen()
        self.assertFalse(os.path.exists(self.video))
        self.assertEqual(self.g.raster.count(), 2)
        self.assertFalse(self.g.im_betrachter)


if __name__ == "__main__":
    unittest.main()
