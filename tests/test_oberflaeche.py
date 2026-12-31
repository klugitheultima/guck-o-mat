"""Oberfläche mit nachgemachtem WLAN; das echte WLAN und die Kamera bleiben unberührt."""
import io
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
except ImportError as fehler:
    raise unittest.SkipTest(f"PySide6 fehlt: {fehler}")

from PIL import Image, ImageChops, ImageDraw

from endoskop import app as app_modul
from endoskop import aufnahme, galerie, markierungen, wlan
from endoskop import werkbank as bank_modul
from endoskop.bildfeld import NEUTRAL
from endoskop.markierungen import zurueckrechnen
from endoskop.guete import Bildtakt, Signalguete
from endoskop.kamera import Testkamera
from endoskop.spieler import Spieler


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
        self.assertFalse(fenster._bild_faden.is_alive())

    def warte(self, bedingung, sekunden=60):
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
        self.assertEqual(len([n for n in os.listdir(self.fotos) if "bestes" not in n]), 1)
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


class Bild(Basis):
    def setUp(self):
        super().setUp()
        self.f = self.fenster(test=True)
        self.f.verbinden()
        self.warte(lambda: self.f.bild_da and len(self.f.letzte) == app_modul.FOTO_BILDER)

    def fotos_nach(self, anzahl):
        self.f.foto()
        self.warte(lambda: not any(f.is_alive() for f in self.f.bote.faeden))
        self.app.processEvents()
        namen = sorted(os.listdir(self.fotos))
        self.assertEqual(len(namen), anzahl, namen)
        return namen

    def test_original_bleibt_unveraendert_neben_verbessertem_foto(self):
        self.f.k_bestes.setChecked(False)
        self.fotos_nach(1)
        self.f.bildfeld.vorgaben["Dunkle Stellen"].click()
        self.f._kurz_vorbei()
        self.assertIn("Bild: Dunkle Stellen", self.f.schild.text)
        jpegs = []
        self.f.aufnahme_umschalten()
        lauf = self.f.aufnahme
        echt = lauf.bild
        lauf.bild = lambda jpeg, *lage: (jpegs.append(jpeg), echt(jpeg, *lage))
        time.sleep(1.1)                # neuer Zeitstempel
        jpeg = self.f.jpeg
        namen = self.fotos_nach(3)
        self.f.aufnahme_stoppen()
        verbessert = [n for n in namen if n.endswith("_verbessert.jpg")]
        self.assertEqual(len(verbessert), 1)
        original = verbessert[0].replace("_verbessert", "")
        with open(os.path.join(self.fotos, original), "rb") as datei:
            self.assertEqual(datei.read(), jpeg)
        self.warte(lambda: jpegs)
        self.assertTrue(all(j[:2] == b"\xff\xd8" for j in jpegs))      # die Aufnahme bekommt das Rohbild

    def test_bestes_foto_wird_mit_dem_original_zusammengefasst(self):
        from endoskop.bestes_foto import Ergebnis
        rot = Image.new("RGB", (640, 480), "red")
        with mock.patch.object(app_modul, "bestes_foto", lambda *_: Ergebnis(rot, 0, 5, "")):
            namen = self.fotos_nach(2)
        self.assertTrue(namen[1].endswith("_bestes-foto.jpg"), namen)
        self.f.zeige_galerie()
        g = self.f.galerie
        self.assertEqual(g.raster.count(), 1)
        self.assertEqual(g.raster.item(0).data(galerie.KENNUNG), "Bestes Foto")
        g.raster.setCurrentRow(0)
        g.oeffne_auswahl()
        self.assertTrue(g.betrachter.pfad.endswith("_bestes-foto.jpg"))
        g.betrachter.wahl_reihe.itemAt(1).widget().click()
        self.assertEqual(os.path.basename(g.betrachter.pfad), namen[0])

        class Datei:
            def __init__(self, pfad):
                self.pfad = pfad

            def moveToTrash(self):
                try:
                    os.unlink(self.pfad)
                except PermissionError:     # Windows: Vorschau liest noch, wie beim echten Papierkorb
                    return False
                return True
        with mock.patch.object(galerie, "QFile", Datei):
            self.antworten = [2, 1]
            g.betrachter.loeschen()
            self.assertEqual(len(os.listdir(self.fotos)), 2)
            g.betrachter.loeschen()    # nur das Original
            self.warte(lambda: os.listdir(self.fotos) == [namen[1]])

    def test_fehler_beim_rechnen_laesst_das_original(self):
        def kaputt(*_):
            raise RuntimeError("Test")
        with mock.patch.object(app_modul, "bestes_foto", kaputt):
            self.fotos_nach(1)
        self.assertEqual(self.f.kurz_text, "Nur das Original ist gespeichert")
        self.assertEqual(self.dialoge, [])

    def test_vorgabe_bleibt_ueber_neustart(self):
        feld = self.f.bildfeld
        feld.vorgaben["Automatisch"].click()
        self.assertEqual([n for n, k in feld.vorgaben.items() if k.isChecked()], ["Automatisch"])
        self.assertEqual(self.fenster(test=True).bildfeld.name, "Automatisch")
        feld.regler["schaerfe"].setze(90)
        self.assertEqual(feld.name, "Eigene Einstellung")
        self.assertFalse(any(k.isChecked() for k in feld.vorgaben.values()))
        self.assertEqual(self.fenster(test=True).bildfeld.regler["schaerfe"].wert, 90)
        feld.k_original.setDown(True)
        feld.k_original.pressed.emit()
        self.assertEqual(feld.anzeige, NEUTRAL)
        self.assertEqual(feld.einstellungen.schaerfe, 90)
        feld.k_original.setDown(False)
        feld.k_original.released.emit()
        self.assertEqual(feld.anzeige.schaerfe, 90)

    def test_zoom_haelt_die_stelle_unter_der_maus(self):
        from endoskop.markierungen import ausrichten
        feld = self.f.bildfeld
        for lage in ((0, False), (90, False), (180, True), (270, True)):
            feld.zoom_zurueck()
            punkt = (0.7, 0.4)         # im gezeigten Bild
            roh = zurueckrechnen([punkt], lage)[0]
            for _ in range(4):
                feld.rollen(1, punkt, lage)
            e = feld.einstellungen
            self.assertAlmostEqual(e.zoom, 1.2 ** 4, places=5)
            gezeigt = ausrichten([((roh[0] - e.x) * e.zoom + 0.5, (roh[1] - e.y) * e.zoom + 0.5)], lage)[0]
            self.assertAlmostEqual(gezeigt[0], 0.7, places=5)
            self.assertAlmostEqual(gezeigt[1], 0.4, places=5)
            feld.ziehen((-5, 5), lage)     # bleibt am Rand stehen
            self.assertLessEqual(feld.einstellungen.x + 0.5 / e.zoom, 1.000001)
            self.assertGreaterEqual(feld.einstellungen.y - 0.5 / e.zoom, -0.000001)
        self.assertTrue(self.f.k_zoom.isVisible())
        self.f.k_zoom.click()
        self.assertFalse(self.f.k_zoom.isVisible())


class Ende(unittest.TestCase):
    def test_programm_endet_sauber_mitten_in_der_aufnahme(self):
        ablauf = """
import sys
from PySide6.QtCore import QTimer
from endoskop.app import Fenster, programm
app = programm()
f = Fenster(test=True, foto_ordner=sys.argv[1], video_ordner=sys.argv[1], einstellungen=sys.argv[1] + "/e.ini")
f.show()
f.verbinden()
f.bildfeld.vorgaben["Dunkle Stellen"].click()
def weiter():
    if not f.bild_da:
        return QTimer.singleShot(50, weiter)
    f.aufnahme_umschalten()
    f.foto()
    f.zeige_galerie()
    QTimer.singleShot(300, f.close)
weiter()
sys.exit(app.exec())
"""
        with tempfile.TemporaryDirectory() as ordner:
            lauf = subprocess.run([sys.executable, "-c", ablauf, ordner], capture_output=True, text=True, timeout=60,
                                  cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            self.assertEqual((lauf.returncode, lauf.stderr.count("terminate")), (0, 0), lauf.stderr)
            videos = [n for n in os.listdir(ordner) if n.endswith(".mp4")]
            self.assertEqual(len(videos), 1)
            self.assertIsNotNone(aufnahme.video_vorschau(os.path.join(ordner, videos[0]))[0])


class GriffTest(Basis):
    def test_tasten_und_pause_bei_diagnose(self):
        ablauf = []

        class FalscherGriff:
            def __init__(self, on_taste, **_):
                self.on_taste = on_taste
                ablauf.append(self)

            def start(self):
                ablauf.append("an")

            def stop(self):
                ablauf.append("aus")

        class RohKamera(Testkamera):
            def _lauf(self, stopp, status, bild):
                super()._lauf(stopp, lambda art, _: status(art, f"Verbunden: {app_modul.RohTcp.titel}, 640x480"), bild)
        with mock.patch.object(app_modul, "Griff", FalscherGriff), \
                mock.patch.object(app_modul.kamera_modul, "Kamera", RohKamera):
            f = self.fenster()
            f.verbinden()
            self.warte(lambda: f.bild_da and "an" in ablauf)
            threading.Thread(target=ablauf[0].on_taste, args=("foto",)).start()
            self.warte(lambda: f.kurz_text == "Foto gespeichert")
            ablauf[0].on_taste("video")
            self.warte(lambda: f.aufnahme)
            ablauf[0].on_taste("video")
            self.warte(lambda: not f.aufnahme and not f.aufnahmen_offen)

            class Diagnose:
                def __init__(self, *_):
                    ablauf.append("Diagnose")
                    self.faden = threading.Thread(target=lambda: None)
                    self.faden.start()

                def exec(self):
                    pass

                def deleteLater(self):
                    pass
            with mock.patch("endoskop.diagnosefenster.DiagnoseFenster", Diagnose):
                f.diagnose()
                self.warte(lambda: ablauf[-1] == "an" and ablauf.count("an") == 2)
            self.assertEqual([a for a in ablauf if isinstance(a, str)], ["an", "aus", "Diagnose", "an"])
            f.trennen()
            self.warte(lambda: f.zustand == "getrennt")
            self.assertEqual(ablauf[-1], "aus")


class SpielerTest(Basis):
    def setUp(self):
        super().setUp()
        self.pfad = os.path.join(self.ordner, "Zähler.mp4")
        # Bild n hat die Helligkeit 2n, so verrät jedes Bild seine Nummer.
        roh = b"".join(bytes([2 * n]) * (160 * 120 * 3) for n in range(90))
        subprocess.run([aufnahme.ffmpeg_pfad(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "160x120",
                        "-framerate", "30", "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", self.pfad],
                       input=roh, check=True, creationflags=aufnahme.OHNE_FENSTER)
        self.spieler, self.bilder, self.enden = Spieler(None), [], []
        self.addCleanup(self.spieler.entladen)
        self.spieler.bild.connect(lambda bild, zeit: self.bilder.append((bild.pixelColor(80, 60).red() / 2, zeit)))
        self.spieler.am_ende.connect(lambda: self.enden.append(True))
        self.spieler.lade(self.pfad)
        self.warte(lambda: self.bilder)

    def test_spruenge_in_der_pause_sind_bildgenau(self):
        self.assertAlmostEqual(self.spieler.dauer, 3, places=3)
        for nummer in (60, 59, 61, 3, 89, 0, 31, 30, 88):
            anzahl = len(self.bilder)
            self.spieler.springe(nummer / 30)
            self.warte(lambda: len(self.bilder) > anzahl)
            gezeigt, zeit = self.bilder[-1]
            self.assertAlmostEqual(gezeigt, nummer, delta=0.8)
            self.assertAlmostEqual(zeit, nummer / 30, places=4)
        self.assertFalse(self.spieler.laeuft)

    def test_abspielen_ende_und_von_vorn(self):
        beginn = time.monotonic()
        self.spieler.start()
        self.warte(lambda: self.enden)
        self.assertGreater(time.monotonic() - beginn, 2.8)      # nicht schneller als das Video
        self.assertFalse(self.spieler.laeuft)
        self.assertAlmostEqual(self.bilder[-1][1], 89 / 30, places=3)
        zeiten = [zeit for _, zeit in self.bilder]
        self.assertEqual(zeiten, sorted(zeiten))
        self.spieler.start()
        self.warte(lambda: self.bilder[-1][1] < 0.5)
        self.spieler.pause()

    def test_entladen_gibt_die_datei_sofort_frei(self):
        self.spieler.start()
        self.spieler.entladen()
        self.assertFalse(any(faden.name == "spieler" for faden in threading.enumerate()))
        os.rename(self.pfad, self.pfad + ".weg")      # ginge unter Windows sonst nicht


class GalerieTest(Basis):
    @classmethod
    def vorlage(cls):
        """Festes Video, 36 Bilder in 1,2 s, unabhängig vom Tempo des Rechners."""
        if not hasattr(cls, "_vorlage"):
            ordner = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            cls.addClassCleanup(ordner.cleanup)
            pfad = os.path.join(ordner.name, "v.mp4")
            roh = b"".join(Image.new("RGB", (320, 240), (6 * n, 80, 80)).tobytes() for n in range(36))
            subprocess.run([aufnahme.ffmpeg_pfad(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                            "320x240", "-framerate", "30", "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            pfad], input=roh, check=True, creationflags=aufnahme.OHNE_FENSTER)
            cls._vorlage = pfad
        return cls._vorlage

    def setUp(self):
        super().setUp()
        self.bild("Endoskop_2026-12-30_09-05-00.jpg", 100)
        os.makedirs(self.videos)
        self.video = os.path.join(self.videos, "Endoskop_2026-12-31_13-16-00.mp4")
        shutil.copyfile(self.vorlage(), self.video)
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
        self.assertAlmostEqual(raster.item(1).data(galerie.DAUER), 1.2, delta=0.05)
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
        self.warte(lambda: not betrachter.player.laeuft)
        vorher = betrachter.bilder_gezeigt
        QTest.mouseClick(betrachter.leiste, Qt.MouseButton.LeftButton,
                         pos=betrachter.leiste.rect().center())
        self.warte(lambda: abs(betrachter.player.stelle - 0.6) < 0.04 and betrachter.bilder_gezeigt > vorher)
        QTest.keyClick(self.f, Qt.Key.Key_Space)      # bis zum Ende, danach wieder springen
        self.warte(lambda: not betrachter.player.laeuft)
        vorher = betrachter.bilder_gezeigt
        QTest.mouseClick(betrachter.leiste, Qt.MouseButton.LeftButton,
                         pos=betrachter.leiste.rect().center())
        self.warte(lambda: betrachter.bilder_gezeigt > vorher and abs(betrachter.player.stelle - 0.6) < 0.04)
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

        versuche = []

        class Datei:
            def __init__(self, pfad):
                self.pfad = pfad

            def moveToTrash(self):
                versuche.append(self.pfad)
                if len(versuche) < 3:
                    return False
                try:
                    os.unlink(self.pfad)
                except PermissionError:
                    versuche.pop()
                    return False
                return True
        with mock.patch.object(galerie, "QFile", Datei):
            self.antworten = [-1, 0]
            self.g.betrachter.loeschen()
            self.assertTrue(os.path.exists(self.video))
            self.g.betrachter.loeschen()
            self.warte(lambda: not self.g.im_betrachter)
        self.assertEqual(versuche, [self.video] * 3)   # zweimal gesperrt wie unter Windows, dann frei
        self.assertFalse(os.path.exists(self.video))
        self.assertEqual(self.g.raster.count(), 2)
        self.assertFalse(self.g.im_betrachter)

    def oeffne_werkbank(self):
        self.g.raster.setCurrentRow(1)
        self.g.oeffne_auswahl()
        self.g.betrachter.k_bearbeiten.click()
        bank = self.g.werkbank
        self.warte(lambda: bank.roh is not None and bank.streifen.dauer > 1 and len(bank.streifen.bilder) == 14)
        return bank

    def test_video_kuerzen(self):
        bank = self.oeffne_werkbank()
        streifen = bank.streifen
        self.assertFalse(bank.k_speichern.isEnabled())
        # Griff am Anfang bis zur Mitte ziehen
        links = Qt.MouseButton.LeftButton
        QTest.mousePress(streifen, links, pos=QPoint(12, 38))
        QTest.mouseMove(streifen, QPoint(streifen.width() // 2 - 12, 38))
        QTest.mouseRelease(streifen, links, pos=QPoint(streifen.width() // 2 - 12, 38))
        self.assertAlmostEqual(streifen.anfang, streifen.dauer / 2, delta=0.05)
        self.warte(lambda: abs(streifen.stelle - streifen.anfang) < 0.05)    # Vorschau folgt
        vorher = streifen.anfang
        QTest.keyClick(self.f, Qt.Key.Key_Right)
        self.assertAlmostEqual(streifen.anfang - vorher, 1 / 30, delta=0.002)
        bank.umschalten()              # spielt nur den Rest und bleibt dann vorn stehen
        self.warte(lambda: bank.player.laeuft)
        self.warte(lambda: not bank.player.laeuft)
        self.warte(lambda: abs(streifen.stelle - streifen.anfang) < 0.05)
        rest = streifen.ende - streifen.anfang
        with open(self.video, "rb") as datei:
            inhalt = datei.read()
        bank.farbe.schwarzweiss.setChecked(True)
        bank.k_speichern.click()
        self.warte(lambda: self.g.im_betrachter)
        neu = self.g.betrachter.pfad
        self.assertTrue(neu.endswith("Endoskop_2026-12-31_13-16-00_bearbeitet.mp4"))
        self.assertIn("Bearbeitet", self.g.betrachter.titel.text())
        bild, dauer = aufnahme.video_vorschau(neu)
        self.assertAlmostEqual(dauer, rest, delta=0.05)
        rot, gruen, blau = bild.getpixel((50, 50))
        self.assertLess(max(rot, gruen, blau) - min(rot, gruen, blau), 4)
        with open(self.video, "rb") as datei:
            self.assertEqual(datei.read(), inhalt)
        self.g.zeige_liste()
        self.assertEqual(self.g.raster.item(0).data(galerie.KENNUNG), "Bearbeitet")

    def test_anfang_und_ende_hier_und_zuruecksetzen(self):
        bank = self.oeffne_werkbank()
        bank.streifen.gesprungen.emit(0.4)
        self.warte(lambda: abs(bank.streifen.stelle - 0.4) < 0.04)
        bank.k_anfang.click()
        bank.streifen.gesprungen.emit(0.8)
        self.warte(lambda: abs(bank.streifen.stelle - 0.8) < 0.04)
        bank.k_ende.click()
        self.assertAlmostEqual(bank.streifen.ende - bank.streifen.anfang, 0.43, delta=0.06)
        self.assertIn("Bleibt: 00:00,4", bank.laenge.text())
        bank.k_neutral.click()
        self.assertFalse(bank.geaendert)

    def test_ruhige_stelle_ist_nur_ein_vorschlag(self):
        bank = self.oeffne_werkbank()
        with mock.patch.object(bank_modul.bearbeitung, "ruhiger_teil", lambda *_: (0.3, 0.9)):
            bank.k_ruhig.click()
            self.warte(lambda: bank.suche is None)
        self.assertEqual((bank.streifen.anfang, bank.streifen.ende), (0.3, 0.9))
        with mock.patch.object(bank_modul.bearbeitung, "ruhiger_teil", lambda *_: None):
            bank.k_ruhig.click()
            self.warte(lambda: bank.suche is None)
        self.assertEqual((bank.streifen.anfang, bank.streifen.ende), (0.3, 0.9))
        self.assertIn("Keine Stelle", bank.laenge.text())

    def test_speichern_abbrechen(self):
        bank = self.oeffne_werkbank()
        bank.farbe.regler["helligkeit"].setze(80)

        def langsam(_quelle, _ziel, _werte, fortschritt, abbruch, **_):
            fortschritt(0.5)
            abbruch.wait(10)
            os.unlink(_ziel)
            raise bank_modul.bearbeitung.Abgebrochen()
        with mock.patch.object(bank_modul.bearbeitung, "video_bearbeiten", langsam):
            bank.k_speichern.click()
            self.warte(lambda: bank.balken.value() == 50)
            QTest.keyClick(self.f, Qt.Key.Key_Escape)
            self.assertTrue(self.g.in_werkbank)
            bank.k_abbrechen.click()
            self.warte(lambda: bank.abbruch is None)
        self.assertEqual(self.dialoge, [])
        self.assertTrue(bank.k_speichern.isVisible())
        self.assertEqual(len(os.listdir(self.videos)), 1)


class Markieren(Basis):
    """Das Video zeigt ein Muster, das je Bild um einen Bildpunkt nach rechts wandert."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ordner = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(ordner.cleanup)
        cls.video_vorlage = os.path.join(ordner.name, "muster.mp4")
        zufall = random.Random(4)
        muster = Image.new("RGB", (400, 240), (120, 100, 90))
        stift = ImageDraw.Draw(muster)
        for _ in range(260):
            x, y, r = zufall.randrange(400), zufall.randrange(240), zufall.randrange(3, 12)
            stift.ellipse((x - r, y - r, x + r, y + r), fill=(zufall.randrange(60, 200),) * 3)
        cls.muster = muster
        roh = b"".join(muster.crop((60 - n, 0, 380 - n, 240)).tobytes() for n in range(45))
        subprocess.run([aufnahme.ffmpeg_pfad(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "320x240",
                        "-framerate", "30", "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.video_vorlage],
                       input=roh, check=True, creationflags=aufnahme.OHNE_FENSTER)

    def setUp(self):
        super().setUp()
        os.makedirs(self.fotos)
        os.makedirs(self.videos)
        self.foto = os.path.join(self.fotos, "Endoskop_2026-12-31_14-00-00.jpg")
        self.muster.crop((0, 0, 320, 240)).save(self.foto, quality=95)
        self.video = os.path.join(self.videos, "Endoskop_2026-12-31_13-16-00.mp4")
        shutil.copyfile(self.video_vorlage, self.video)
        self.f = self.fenster(test=True)
        self.f.zeige_galerie()
        self.bank, self.feld = self.f.galerie.werkbank, self.f.galerie.werkbank.marken

    def oeffne(self, pfad):
        self.f.galerie.zeige_datei(pfad)
        self.f.galerie.betrachter.k_markieren.click()
        self.warte(lambda: self.bank.roh is not None)
        self.app.processEvents()

    def stelle(self, x, y):
        r = self.bank.flaeche.bildrechteck()
        return QPoint(round(r.x() + x * r.width()), round(r.y() + y * r.height()))

    def ziehe(self, *punkte):
        f, links = self.bank.flaeche, Qt.MouseButton.LeftButton
        QTest.mousePress(f, links, pos=self.stelle(*punkte[0]))
        for punkt in punkte[1:]:
            ereignis = QMouseEvent(QEvent.Type.MouseMove, QPointF(self.stelle(*punkt)),
                                   QPointF(f.mapToGlobal(self.stelle(*punkt))), links, links,
                                   Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(f, ereignis)
        QTest.mouseRelease(f, links, pos=self.stelle(*punkte[-1]))

    def zeichne(self, art, *punkte, text=""):
        self.feld.werkzeuge[art].click()
        self.ziehe(*punkte)
        self.assertTrue(self.feld.schreibt)
        QTest.keyClicks(self.feld.eingabe, text)
        QTest.keyClick(self.feld.eingabe, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertFalse(self.feld.schreibt)

    def test_foto_zeichnen_aendern_speichern(self):
        with open(self.foto, "rb") as datei:
            vorher = datei.read()
        self.oeffne(self.foto)
        self.assertFalse(self.bank.k_speichern.isEnabled())
        self.zeichne("kreis", (0.5, 0.5), (0.62, 0.5), text="Riss am Rand")
        self.zeichne("punkt", (0.2, 0.3), text="Rost")
        self.zeichne("frei", (0.7, 0.7), (0.8, 0.7), (0.8, 0.85), (0.7, 0.85))
        self.assertEqual([m.text for m in self.feld.marken], ["Riss am Rand", "Rost", ""])
        self.assertEqual(len({m.farbe for m in self.feld.marken}), 3)
        kreis = self.feld.marken[0]
        self.assertAlmostEqual(kreis.punkte[0][0], 0.5, delta=0.01)
        self.ziehe((0.5, 0.5), (0.4, 0.4))
        self.assertAlmostEqual(kreis.punkte[0][0], 0.4, delta=0.01)
        self.feld.farben[6].click()
        self.assertEqual(kreis.farbe, 6)
        QTest.keyClick(self.f, Qt.Key.Key_Delete)
        self.assertEqual(len(self.feld.marken), 2)
        for _ in range(3):             # Löschen, Farbe, Verschieben
            self.feld.k_undo.click()
        self.assertEqual(len(self.feld.marken), 3)
        self.assertAlmostEqual(self.feld.marken[0].punkte[0][0], 0.5, delta=0.01)
        self.assertEqual(self.feld.marken[0].farbe, 0)
        self.assertEqual(len(markierungen.laden(self.foto)), 3)     # liegt schon neben dem Foto
        self.bank.k_speichern.click()
        self.warte(lambda: self.f.galerie.im_betrachter)
        neu = self.f.galerie.betrachter.pfad
        self.assertTrue(neu.endswith("14-00-00_markiert.jpg"))
        with Image.open(neu) as bild, Image.open(self.foto) as alt:
            self.assertIsNotNone(ImageChops.difference(bild.convert("RGB"), alt.convert("RGB")).getbbox())
        with open(self.foto, "rb") as datei:
            self.assertEqual(datei.read(), vorher)

        class Datei:
            def __init__(self, pfad):
                self.pfad = pfad

            def moveToTrash(self):
                try:
                    os.unlink(self.pfad)
                except PermissionError:     # Windows: Vorschau liest noch, wie beim echten Papierkorb
                    return False
                return True
        self.oeffne(self.foto)
        self.assertEqual(len(self.feld.marken), 3)
        self.bank.schliessen()
        with mock.patch.object(galerie, "QFile", Datei):
            self.antworten = [0]
            self.f.galerie.betrachter.loeschen()
            self.warte(lambda: os.listdir(self.fotos) == [os.path.basename(neu)])     # auch die Beidatei ist weg

    def test_esc_beendet_erst_zeichnen_und_schreiben(self):
        self.oeffne(self.foto)
        self.feld.werkzeuge["punkt"].click()
        QTest.keyClick(self.f, Qt.Key.Key_Escape)
        self.assertIsNone(self.feld.werkzeug)
        self.assertTrue(self.f.galerie.in_werkbank)
        self.feld.werkzeuge["punkt"].click()
        self.ziehe((0.5, 0.5))
        QTest.keyClick(self.f, Qt.Key.Key_Escape)
        self.assertFalse(self.feld.schreibt)
        self.assertTrue(self.f.galerie.in_werkbank)
        QTest.keyClick(self.f, Qt.Key.Key_Escape)
        self.assertFalse(self.f.galerie.in_werkbank)

    def test_hoechstens_zehn(self):
        self.oeffne(self.foto)
        for n in range(10):
            self.zeichne("punkt", (0.05 + n * 0.09, 0.5))
        self.assertFalse(self.feld.werkzeuge["punkt"].isEnabled())
        self.assertIn("Mehr als 10", self.feld.hinweis.text())

    def test_video_verfolgen_korrigieren_und_geglaettet_speichern(self):
        self.oeffne(self.video)
        self.zeichne("kreis", (0.4, 0.5), (0.48, 0.5), text="Riss")
        self.assertTrue(self.feld.k_verfolgen.isEnabled())
        self.feld.k_verfolgen.click()
        self.warte(lambda: self.bank.abbruch is None)
        self.assertEqual(self.dialoge, [])
        self.assertFalse(self.feld.k_verfolgen.isEnabled())
        self.assertEqual(self.feld.meldung, "")
        self.assertTrue(self.bank.streifen.bereiche[1])
        self.bank.player.pause()
        m = self.feld.marken[0]
        self.bank.player.springe(1.0)
        self.warte(lambda: abs(self.feld.zeit - 1.0) < 0.02)
        (_, lage), = self.feld.sichtbare()
        self.assertAlmostEqual(lage.x, 0.4 + 30 / 320, delta=0.03)       # wandert mit
        self.ziehe((lage.x, 0.5), (lage.x, 0.6))
        self.assertEqual(len(m.anker), 1)
        self.assertTrue(self.feld.veraltet)
        self.feld.k_undo.click()
        self.assertFalse(self.feld.veraltet)

        self.bank.farbe.glaetten.setChecked(True)
        self.assertEqual(self.bank.k_speichern.text(), "Mit Markierungen speichern")
        self.bank.k_speichern.click()
        self.warte(lambda: self.bank.abbruch is None)
        self.assertEqual(self.dialoge, [])
        neu = self.f.galerie.betrachter.pfad
        self.assertTrue(neu.endswith("_bearbeitet.mp4"))
        self.assertAlmostEqual(aufnahme.video_vorschau(neu)[1], 1.5, delta=0.05)
        self.f.galerie.anhalten()

        def gelb(sekunden):
            """Schwerpunkt der gelben Linie im gespeicherten Video"""
            roh = subprocess.run([aufnahme.ffmpeg_pfad(), "-v", "error", "-i", neu, "-ss", str(sekunden), "-frames:v",
                                  "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
            stellen = [i // 3 % 320 for i in range(0, len(roh), 3)
                       if roh[i] > 150 and roh[i + 1] > 150 and roh[i + 2] < 90 and i // 960 > 100 and i // 960 < 140]
            self.assertGreater(len(stellen), 20)
            return sum(stellen) / len(stellen)
        self.assertGreater(gelb(1.2), gelb(0.1) + 3)

    def test_nicht_verfolgbare_stelle_wird_verstaendlich_gemeldet(self):
        self.oeffne(self.video)
        self.zeichne("punkt", (0.5, 0.5), text="Rost")

        class Nichts:
            aktuell = staticmethod(lambda m: True)
            sichtbarer_anteil = staticmethod(lambda id_: 0.0)
            bereiche_sichtbar = staticmethod(lambda id_: [])
            lagen = staticmethod(lambda zeit, m: {})
            speichern = staticmethod(lambda pfad: None)
        with mock.patch.object(bank_modul, "verfolgen", lambda *_: Nichts()):
            self.feld.k_verfolgen.click()
            self.warte(lambda: self.bank.abbruch is None)
        self.assertIn("„Rost“ ließ sich nicht verfolgen", self.feld.hinweis.text())


if __name__ == "__main__":
    unittest.main()
