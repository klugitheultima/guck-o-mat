"""Oberfläche: Livebild, große Knöpfe, Galerie."""
import io
import os
import signal
import sys
import threading

from PIL import Image
from PySide6.QtCore import QFile, QObject, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QIcon, QImage, QKeySequence, QPainter,
                           QPixmap, QShortcut)
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import kamera as kamera_modul
from . import wlan
from .aufnahme import Aufnahme, AufnahmeFehler, speichere_foto, umformen, video_vorschau

SEITE = 60          # so viele Aufnahmen zeigt die Galerie auf einmal
START_TEXT = "Endoskop einschalten,\ndann auf „Verbinden“ drücken."

STIL = """
QWidget { background: #23272b; color: #f2f2f2; font-size: 17px; }
QPushButton { background: #3d444b; border: 1px solid #59626b; border-radius: 8px;
              padding: 8px 12px; min-height: 48px; font-size: 19px; font-weight: 600; }
QPushButton:hover { background: #4b545d; }
QPushButton:pressed { background: #2c3237; }
QPushButton:disabled { color: #7d858c; background: #2b3034; border-color: #383e43; }
QPushButton#haupt { background: #1f6fb5; border-color: #3a8bd1; }
QPushButton#haupt:hover { background: #2a7fc8; }
QPushButton#haupt:disabled { background: #2a4358; color: #a9b6c1; }
QPushButton[laeuft="true"], QPushButton#loeschen { background: #b3261e; border-color: #dc4a41; }
QLineEdit, QListWidget { background: #181b1e; border: 1px solid #59626b; border-radius: 6px; padding: 6px; }
QLineEdit { min-height: 36px; }
QListWidget::item:selected { background: #1f6fb5; }
QMessageBox QPushButton, QDialog QPushButton { min-height: 36px; font-size: 17px; }
"""


def zu_qimage(bild):
    bild = bild.convert("RGB")
    return QImage(bild.tobytes(), bild.width, bild.height, bild.width * 3,
                  QImage.Format.Format_RGB888).copy()


def knopf(text, aktion, name=None, tipp=None):
    neu = QPushButton(text)
    # Ohne Fokus, damit die Leertaste immer ein Foto macht.
    neu.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    neu.clicked.connect(lambda: aktion())
    if name:
        neu.setObjectName(name)
    if tipp:
        neu.setToolTip(tipp)
    return neu


def reihe(*teile):
    zeile = QHBoxLayout()
    zeile.setSpacing(8)
    for teil in teile:
        zeile.addWidget(teil, 1)
    return zeile


def zeit_text(sekunden):
    sekunden = int(sekunden)
    return f"{sekunden // 60:02d}:{sekunden % 60:02d}"


class Bildflaeche(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 240)
        self.bild = None
        self.text = ""
        self.aufnahme_text = ""

    def zeige(self, bild=None, text=""):
        self.bild, self.text = bild, text
        self.update()

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.fillRect(self.rect(), QColor("black"))
        if self.bild is not None:
            groesse = QSize(self.bild.size()).scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            ziel = QRectF((self.width() - groesse.width()) / 2, (self.height() - groesse.height()) / 2,
                          groesse.width(), groesse.height())
            maler.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            maler.drawImage(ziel, self.bild)
        schrift = maler.font()
        if self.text:
            maler.fillRect(self.rect(), QColor(0, 0, 0, 160))
            schrift.setPixelSize(max(20, min(34, self.width() // 28)))
            maler.setFont(schrift)
            maler.setPen(QColor("white"))
            maler.drawText(self.rect().adjusted(30, 20, -30, -20),
                           Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)
        if self.aufnahme_text:
            schrift.setPixelSize(24)
            schrift.setBold(True)
            maler.setFont(schrift)
            maler.setRenderHint(QPainter.RenderHint.Antialiasing)
            breite = maler.fontMetrics().horizontalAdvance(self.aufnahme_text)
            maler.setPen(Qt.PenStyle.NoPen)
            maler.setBrush(QColor(0, 0, 0, 170))
            maler.drawRoundedRect(14, 14, breite + 58, 44, 8, 8)
            maler.setBrush(QColor("#ff3b30"))
            maler.drawEllipse(26, 27, 18, 18)
            maler.setPen(QColor("white"))
            maler.drawText(54, 14, breite + 4, 44, Qt.AlignmentFlag.AlignVCenter, self.aufnahme_text)


class WlanDialog(QDialog):
    """Anderes WLAN auswählen, für andere Kameramodelle."""

    def __init__(self, eltern, netze):
        super().__init__(eltern)
        self.setWindowTitle("Anderes WLAN wählen")
        self.setMinimumWidth(460)
        self.liste = QListWidget()
        for ssid, signal_staerke in netze:
            eintrag = QListWidgetItem(f"{ssid}   ({signal_staerke} %)")
            eintrag.setData(Qt.ItemDataRole.UserRole, ssid)
            self.liste.addItem(eintrag)
        self.name = QLineEdit()
        self.passwort = QLineEdit()
        self.passwort.setPlaceholderText("leer lassen, wenn keines nötig ist")
        self.liste.currentItemChanged.connect(
            lambda neu, _alt: neu and self.name.setText(neu.data(Qt.ItemDataRole.UserRole)))
        self.weiter = QPushButton("Verbinden")
        self.weiter.setObjectName("haupt")
        self.weiter.setDefault(True)
        self.weiter.setEnabled(False)
        self.weiter.clicked.connect(self.accept)
        self.name.textChanged.connect(lambda text: self.weiter.setEnabled(bool(text.strip())))
        zurueck = QPushButton("Abbrechen")
        zurueck.setAutoDefault(False)
        zurueck.clicked.connect(self.reject)
        aufbau = QVBoxLayout(self)
        aufbau.addWidget(QLabel("WLAN des Endoskops auswählen:"))
        aufbau.addWidget(self.liste)
        aufbau.addWidget(QLabel("Name des WLANs:"))
        aufbau.addWidget(self.name)
        aufbau.addWidget(QLabel("Passwort (steht in der Anleitung des Endoskops):"))
        aufbau.addWidget(self.passwort)
        aufbau.addLayout(reihe(zurueck, self.weiter))


class Bote(QObject):
    """Bringt Ergebnisse aus Hintergrund-Threads in den Qt-Thread."""
    aufruf = Signal(object)
    bild = Signal()
    status = Signal(int, str, str)

    def __init__(self):
        super().__init__()
        self.aufruf.connect(self._ausfuehren, Qt.ConnectionType.QueuedConnection)

    def _ausfuehren(self, aktion):
        aktion()


class Fenster(QWidget):
    def __init__(self, test=False, ip=None, protokoll=None, foto_ordner=None, video_ordner=None):
        super().__init__()
        self.setWindowTitle("Endoskop")
        self.resize(1060, 760)
        self.test, self.ip, self.protokoll = test, ip, protokoll
        orte = QStandardPaths.StandardLocation
        self.foto_ordner = foto_ordner or self._ordner(orte.PicturesLocation, "Bilder")
        self.video_ordner = video_ordner or self._ordner(orte.MoviesLocation, "Videos")

        self.zustand = "getrennt"      # getrennt | verbindet | verbunden | trennt
        self.bild_da = False
        self.kamera = None
        self.kamera_nr = 0
        self.jpeg = None
        self.drehung = 0
        self.gespiegelt = False
        self.aufnahme = None
        self.aufnahmen_offen = []
        self.wlan_geaendert = False
        self.wlan_vorher = None
        self.schliesst = False
        self.fertig = False
        self.faeden = []

        self.bote = Bote()
        self.bote.bild.connect(self._bild_zeigen, Qt.ConnectionType.QueuedConnection)
        self.bote.status.connect(self._kamera_status, Qt.ConnectionType.QueuedConnection)
        self._bild_sperre = threading.Lock()
        self._bild_neu = threading.Event()
        self._bild_fertig = None

        self.seiten = QStackedWidget()
        self.seiten.addWidget(self._live_seite())
        self.seiten.addWidget(self._galerie_seite())
        self.seiten.addWidget(self._einzel_seite())
        aufbau = QVBoxLayout(self)
        aufbau.setContentsMargins(0, 0, 0, 0)
        aufbau.addWidget(self.seiten)

        for taste, aktion in (("Space", self.foto), ("R", self.aufnahme_umschalten),
                              ("F11", self.vollbild), ("Esc", self._zurueck),
                              ("Left", lambda: self._blaettern(-1)),
                              ("Right", lambda: self._blaettern(1))):
            kuerzel = QShortcut(QKeySequence(taste), self)
            kuerzel.setAutoRepeat(False)
            kuerzel.activated.connect(aktion)

        self.uhr = QTimer(self)
        self.uhr.timeout.connect(self._takt)
        self.uhr.start(250)
        threading.Thread(target=self._bild_schleife, daemon=True).start()
        self._knoepfe()

    @staticmethod
    def _ordner(ort, ersatz):
        return os.path.join(QStandardPaths.writableLocation(ort)
                            or os.path.join(os.path.expanduser("~"), ersatz), "Endoskop")

    # --- Aufbau ---------------------------------------------------------

    def _live_seite(self):
        self.flaeche = Bildflaeche()
        self.flaeche.text = START_TEXT
        self.meldung = QLabel("Nicht verbunden")
        self.meldung.setWordWrap(True)
        self.k_verbinden = knopf("Verbinden", self.verbinden_umschalten, "haupt")
        self.k_foto = knopf("Foto", self.foto, tipp="Leertaste")
        self.k_aufnahme = knopf("● Aufnahme", self.aufnahme_umschalten, tipp="Taste R")
        self.k_drehen = knopf("Drehen", self.drehen, tipp="Bild um 90° drehen")
        self.k_spiegeln = knopf("Spiegeln", self.spiegeln)
        self.k_vollbild = knopf("Vollbild", self.vollbild, tipp="F11, beenden mit Esc")
        self.k_galerie = knopf("Galerie", self.galerie_oeffnen, tipp="Fotos und Videos ansehen")
        seite = QWidget()
        aufbau = QVBoxLayout(seite)
        aufbau.setContentsMargins(8, 8, 8, 8)
        aufbau.addWidget(self.flaeche, 1)
        aufbau.addWidget(self.meldung)
        aufbau.addLayout(reihe(self.k_verbinden, self.k_foto, self.k_aufnahme, self.k_drehen,
                               self.k_spiegeln, self.k_vollbild, self.k_galerie))
        return seite

    def _galerie_seite(self):
        self.galerie = QListWidget()
        self.galerie.setViewMode(QListWidget.ViewMode.IconMode)
        self.galerie.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.galerie.setMovement(QListWidget.Movement.Static)
        self.galerie.setIconSize(QSize(220, 165))
        self.galerie.setGridSize(QSize(244, 222))
        self.galerie.setWordWrap(True)
        self.galerie.itemClicked.connect(lambda e: self._einzeln(self.galerie.row(e)))
        self.galerie.itemActivated.connect(lambda e: self._einzeln(self.galerie.row(e)))
        self.galerie_text = QLabel()
        self.k_mehr = knopf("Mehr anzeigen", self._mehr)
        self.galerie_dateien = []
        self.galerie_nr = 0
        self.gezeigt = 0
        self.position = 0
        seite = QWidget()
        aufbau = QVBoxLayout(seite)
        aufbau.setContentsMargins(8, 8, 8, 8)
        aufbau.addWidget(self.galerie_text)
        aufbau.addWidget(self.galerie, 1)
        aufbau.addWidget(self.k_mehr)
        aufbau.addLayout(reihe(
            knopf("Zurück zur Kamera", self._zur_kamera, "haupt"),
            knopf("Foto-Ordner öffnen", lambda: self._ordner_oeffnen(self.foto_ordner)),
            knopf("Video-Ordner öffnen", lambda: self._ordner_oeffnen(self.video_ordner))))
        return seite

    def _einzel_seite(self):
        self.einzelbild = Bildflaeche()
        self.einzel_text = QLabel()
        self.k_abspielen = knopf("Video abspielen", self._abspielen)
        self.k_vor = knopf("◀", lambda: self._blaettern(-1), tipp="Neuere Aufnahme")
        self.k_nach = knopf("▶", lambda: self._blaettern(1), tipp="Ältere Aufnahme")
        seite = QWidget()
        aufbau = QVBoxLayout(seite)
        aufbau.setContentsMargins(8, 8, 8, 8)
        aufbau.addWidget(self.einzelbild, 1)
        aufbau.addWidget(self.einzel_text)
        aufbau.addLayout(reihe(knopf("Zurück", self.galerie_oeffnen, "haupt"), self.k_vor, self.k_nach,
                               self.k_abspielen, knopf("Löschen", self._loeschen, "loeschen")))
        return seite

    # --- Hilfen ---------------------------------------------------------

    def _hintergrund(self, arbeit, fertig):
        """arbeit() im Thread, danach fertig(ergebnis, fehler) im Qt-Thread."""
        def lauf():
            ergebnis = fehler = None
            try:
                ergebnis = arbeit()
            except Exception as ausnahme:
                fehler = ausnahme
            self.bote.aufruf.emit(lambda: fertig(ergebnis, fehler))
        faden = threading.Thread(target=lauf, daemon=True)
        self.faeden = [f for f in self.faeden if f.is_alive()] + [faden]
        faden.start()

    def _fehler(self, text):
        QMessageBox.warning(self, "Endoskop", str(text))

    def _knoepfe(self):
        texte = {"getrennt": "Verbinden", "verbindet": "Verbinde …",
                 "verbunden": "Trennen", "trennt": "Trenne …"}
        self.k_verbinden.setText(texte[self.zustand])
        self.k_verbinden.setEnabled(self.zustand in ("getrennt", "verbunden") and not self.schliesst)
        self.k_foto.setEnabled(self.bild_da and not self.schliesst)
        laeuft = self.aufnahme is not None
        self.k_aufnahme.setEnabled((self.bild_da or laeuft) and not self.schliesst)
        self.k_aufnahme.setText("■ Stopp" if laeuft else "● Aufnahme")
        if self.k_aufnahme.property("laeuft") != laeuft:
            self.k_aufnahme.setProperty("laeuft", laeuft)
            self.k_aufnahme.style().unpolish(self.k_aufnahme)
            self.k_aufnahme.style().polish(self.k_aufnahme)
        self.setWindowTitle("Endoskop – Aufnahme läuft" if laeuft else "Endoskop")
        self._takt()

    def _takt(self):
        text = "Aufnahme " + zeit_text(self.aufnahme.dauer) if self.aufnahme else ""
        if text != self.flaeche.aufnahme_text:
            self.flaeche.aufnahme_text = text
            self.flaeche.update()

    # --- Livebild -------------------------------------------------------

    def _neues_bild(self, nummer, jpeg):
        """Läuft im Kamera-Thread."""
        if nummer != self.kamera_nr:
            return
        self.jpeg = jpeg
        aufnahme = self.aufnahme
        if aufnahme:
            aufnahme.bild(jpeg, self.drehung, self.gespiegelt)
        self._bild_neu.set()

    def _bild_schleife(self):
        """Dekodiert immer nur das neueste Bild; höchstens ein Signal ist unterwegs."""
        while True:
            self._bild_neu.wait()
            self._bild_neu.clear()
            jpeg = self.jpeg
            if jpeg is None:
                continue
            try:
                bild = zu_qimage(umformen(Image.open(io.BytesIO(jpeg)).convert("RGB"),
                                          self.drehung, self.gespiegelt))
            except Exception:
                continue               # beschädigtes Bild, das nächste kommt gleich
            with self._bild_sperre:
                wartet = self._bild_fertig is not None
                self._bild_fertig = bild
            if not wartet:
                self.bote.bild.emit()

    def _bild_zeigen(self):
        with self._bild_sperre:
            bild, self._bild_fertig = self._bild_fertig, None
        if bild is None or self.jpeg is None:
            return
        self.flaeche.bild = bild
        if self.zustand == "verbunden" and not self.bild_da and self.kamera_ok:
            self.bild_da = True
            self.flaeche.text = ""
            self._knoepfe()
        self.flaeche.update()

    def drehen(self):
        self.drehung = (self.drehung + (270 if self.gespiegelt else 90)) % 360
        self._bild_neu.set()

    def spiegeln(self):
        self.gespiegelt = not self.gespiegelt
        self._bild_neu.set()

    def vollbild(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        self.k_vollbild.setText("Fenster" if self.isFullScreen() else "Vollbild")

    def _zurueck(self):
        if self.isFullScreen():
            self.vollbild()
        elif self.seiten.currentIndex() == 2:
            self.galerie_oeffnen()
        elif self.seiten.currentIndex() == 1:
            self._zur_kamera()

    # --- Verbindung -----------------------------------------------------

    def verbinden_umschalten(self):
        if self.schliesst:
            return
        if self.zustand == "verbunden":
            self._trennen()
        elif self.zustand == "getrennt":
            if self.test:
                self._kamera_starten(None)
            else:
                self._wlan_verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)

    def _wlan_verbinden(self, ssid, passwort):
        self.zustand = "verbindet"
        self._melden("Verbinde mit dem Endoskop …\nDas kann bis zu einer halben Minute dauern.")
        self._knoepfe()
        self._hintergrund(lambda: self._wlan_arbeit(ssid, passwort), self._wlan_fertig)

    def _wlan_arbeit(self, ssid, passwort):
        if ssid == wlan.STANDARD_SSID and kamera_modul.erreichbar(
                self.ip or kamera_modul.KAMERA_IP, timeout=2.0):
            return None                # Kamera liefert schon Bilder: WLAN nicht anfassen
        vorher = wlan.aktive_verbindung()
        try:
            schnittstelle = wlan.verbinden(ssid, passwort)
        except Exception:
            if vorher and wlan.aktive_verbindung() != vorher:
                self.wlan_vorher, self.wlan_geaendert = vorher, True
                self._wlan_zurueck()
            raise
        # War der Rechner schon im Kamera-WLAN, bleibt es am Ende auch so.
        if wlan.aktive_verbindung() != vorher:
            self.wlan_vorher, self.wlan_geaendert = vorher, True
        return schnittstelle

    def _wlan_zurueck(self):
        if self.wlan_geaendert:
            wlan.trennen(self.wlan_vorher)
            self.wlan_geaendert, self.wlan_vorher = False, None

    def _wlan_fertig(self, schnittstelle, fehler):
        if self.schliesst:
            return
        if fehler is None:
            self._kamera_starten(schnittstelle)
            return
        self.zustand = "getrennt"
        self._melden(START_TEXT, "Nicht verbunden")
        self._knoepfe()
        text = (f"{str(fehler).replace(wlan.VON_HAND, '').strip()}\n\n"
                "Sie können das WLAN auch von Hand in den WLAN-Einstellungen des Computers auswählen "
                f"(beim KS Tools beginnt der Name mit „{wlan.STANDARD_SSID}“, Passwort "
                f"{wlan.STANDARD_PASSWORT}) und danach hier auf „WLAN ist verbunden“ drücken.").strip()
        frage = QMessageBox(QMessageBox.Icon.Information, "Verbinden", text, parent=self)
        rolle = QMessageBox.ButtonRole
        nochmal = frage.addButton("Erneut versuchen", rolle.AcceptRole)
        anderes = frage.addButton("Anderes WLAN …", rolle.ActionRole)
        von_hand = frage.addButton("WLAN ist verbunden", rolle.ActionRole)
        frage.addButton("Abbrechen", rolle.RejectRole)
        frage.exec()
        if self.schliesst:
            return
        if frage.clickedButton() is nochmal:
            self.verbinden_umschalten()
        elif frage.clickedButton() is von_hand:
            self._kamera_starten(None)
        elif frage.clickedButton() is anderes:
            self._melden("Suche WLAN-Netze …")
            self.zustand = "verbindet"
            self._knoepfe()
            self._hintergrund(wlan.netze, self._wlan_waehlen)

    def _wlan_waehlen(self, netze, _fehler):
        if self.schliesst:
            return
        self.zustand = "getrennt"
        self._melden(START_TEXT, "Nicht verbunden")
        self._knoepfe()
        dialog = WlanDialog(self, netze or [])
        if dialog.exec() == QDialog.DialogCode.Accepted and not self.schliesst:
            self._wlan_verbinden(dialog.name.text().strip(), dialog.passwort.text())

    def _kamera_starten(self, schnittstelle):
        self.kamera_nr += 1
        nummer = self.kamera_nr
        self.jpeg = None
        self.bild_da = False
        self.kamera_ok = True
        self.zustand = "verbunden"
        self.flaeche.bild = None
        self._melden("Warte auf das Kamerabild …")
        self._knoepfe()
        klasse = kamera_modul.Testkamera if self.test else kamera_modul.Kamera
        try:
            self.kamera = klasse(lambda jpeg, _zeit: self._neues_bild(nummer, jpeg),
                                 lambda art, text: self.bote.status.emit(nummer, art, text),
                                 ip=self.ip, protokoll=self.protokoll, interface=schnittstelle)
            self.kamera.start()
        except Exception as fehler:
            self._trennen()
            self._fehler(f"Die Kamera konnte nicht gestartet werden: {fehler}")

    def _kamera_status(self, nummer, art, text):
        if nummer != self.kamera_nr or self.zustand != "verbunden" or self.schliesst:
            return
        self.kamera_ok = art == "verbunden"
        if self.kamera_ok:
            self.meldung.setText(text or "Verbunden")
        else:
            self.bild_da = False
            zusatz = "\nIst das Endoskop eingeschaltet und in der Nähe?" if art != "suche" else ""
            self._melden((text or "Suche die Kamera …") + zusatz, text)
        self._knoepfe()

    def _melden(self, gross, klein=None):
        self.flaeche.text = gross
        self.flaeche.update()
        self.meldung.setText(klein or gross.replace("\n", " "))

    def _trennen(self):
        self.zustand = "trennt"
        self.kamera_nr += 1
        self.bild_da = False
        self.aufnahme_stoppen()
        kamera, self.kamera = self.kamera, None
        self._melden("Trenne …")
        self._knoepfe()

        def arbeit():
            if kamera:
                kamera.stop()
            self._wlan_zurueck()
        self._hintergrund(arbeit, self._getrennt)

    def _getrennt(self, _ergebnis, fehler):
        if self.schliesst:
            return
        self.zustand = "getrennt"
        self.jpeg = None
        self.flaeche.bild = None
        self._melden(START_TEXT, "Nicht verbunden")
        self._knoepfe()
        if fehler:
            self.wlan_geaendert = False
            self._fehler(f"Das vorherige WLAN konnte nicht wiederhergestellt werden.\n\n{fehler}")

    # --- Foto und Video -------------------------------------------------

    def foto(self):
        jpeg = self.jpeg
        if self.seiten.currentIndex() != 0 or not self.bild_da or jpeg is None or self.schliesst:
            return
        drehung, gespiegelt = self.drehung, self.gespiegelt
        self._hintergrund(lambda: speichere_foto(jpeg, self.foto_ordner, drehung, gespiegelt),
                          self._foto_fertig)

    def _foto_fertig(self, pfad, fehler):
        if fehler:
            self._fehler(fehler)
        else:
            self.meldung.setText("Foto gespeichert: " + os.path.basename(pfad))

    def aufnahme_umschalten(self):
        if self.aufnahme:
            self.aufnahme_stoppen()
        elif self.bild_da and not self.schliesst:
            try:
                aufnahme = Aufnahme(self.video_ordner, lambda a: self.bote.aufruf.emit(
                    lambda: self._aufnahme_fertig(a)))
            except AufnahmeFehler as fehler:
                self._fehler(fehler)
                return
            self.aufnahmen_offen.append(aufnahme)
            if self.jpeg:
                aufnahme.bild(self.jpeg, self.drehung, self.gespiegelt)
            self.aufnahme = aufnahme
            self.meldung.setText("Aufnahme läuft …")
            self._knoepfe()

    def aufnahme_stoppen(self):
        if self.aufnahme:
            self.aufnahme.stopp()
            self.aufnahme = None
            self.meldung.setText("Video wird gespeichert …")
            self._knoepfe()

    def _aufnahme_fertig(self, aufnahme):
        if aufnahme in self.aufnahmen_offen:
            self.aufnahmen_offen.remove(aufnahme)
        if self.aufnahme is aufnahme:
            self.aufnahme = None
            self._knoepfe()
        if self.schliesst:
            return                     # _beendet meldet Fehler
        if aufnahme.fehler:
            self.meldung.setText("Aufnahme fehlgeschlagen")
            self._fehler(aufnahme.fehler)
            return
        self.meldung.setText("Video gespeichert: " + os.path.basename(aufnahme.pfad))
        if aufnahme.hinweis:
            self._fehler(aufnahme.hinweis + "\nDas Video bis dahin ist gespeichert.")

    # --- Galerie --------------------------------------------------------

    def _dateien(self):
        offen = {a.pfad for a in self.aufnahmen_offen}
        gefunden = []
        for ordner, endungen in ((self.foto_ordner, (".jpg", ".jpeg", ".png")),
                                 (self.video_ordner, (".mp4",))):
            try:
                with os.scandir(ordner) as eintraege:
                    gefunden += [(e.stat().st_mtime, e.path) for e in eintraege
                                 if e.name.lower().endswith(endungen) and e.path not in offen]
            except OSError:
                pass
        return [pfad for _, pfad in sorted(gefunden, reverse=True)]

    def galerie_oeffnen(self):
        self.galerie_nr += 1
        self.galerie.clear()
        self.galerie_dateien = self._dateien()
        self.gezeigt = 0
        self._mehr()
        self.seiten.setCurrentIndex(1)

    def _mehr(self):
        neu = self.galerie_dateien[self.gezeigt:self.gezeigt + SEITE]
        leer = QPixmap(self.galerie.iconSize())
        leer.fill(QColor("#181b1e"))
        for pfad in neu:
            art = "Video" if pfad.lower().endswith(".mp4") else "Foto"
            name = os.path.splitext(os.path.basename(pfad))[0].removeprefix("Endoskop_")
            eintrag = QListWidgetItem(QIcon(leer), f"{art}\n{name.replace('_', '  ', 1)}")
            eintrag.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.galerie.addItem(eintrag)
        start, self.gezeigt = self.gezeigt, self.gezeigt + len(neu)
        gesamt = len(self.galerie_dateien)
        self.galerie_text.setText(f"{gesamt} Fotos und Videos, neueste zuerst" if gesamt
                                  else "Noch keine Fotos oder Videos vorhanden.")
        self.k_mehr.setVisible(self.gezeigt < gesamt)
        threading.Thread(target=self._vorschau_schleife, args=(self.galerie_nr, start, neu),
                         daemon=True).start()

    def _vorschau_schleife(self, nummer, start, dateien):
        for zeile, pfad in enumerate(dateien, start):
            if nummer != self.galerie_nr:
                return
            try:
                bild = self._laden(pfad, 440)
                bild.thumbnail((440, 330))
                fertig = zu_qimage(bild)
            except Exception:
                continue
            self.bote.aufruf.emit(lambda z=zeile, b=fertig: self._vorschau(nummer, z, b))

    def _vorschau(self, nummer, zeile, bild):
        eintrag = self.galerie.item(zeile) if nummer == self.galerie_nr else None
        if eintrag:
            eintrag.setIcon(QIcon(QPixmap.fromImage(bild)))

    @staticmethod
    def _laden(pfad, breite=1280):
        if pfad.lower().endswith(".mp4"):
            bild = video_vorschau(pfad, breite)
            if bild is None:
                raise OSError("Video nicht lesbar")
            return bild
        with Image.open(pfad) as bild:
            return bild.convert("RGB")

    def _einzeln(self, zeile):
        if not 0 <= zeile < len(self.galerie_dateien):
            return
        self.position = zeile
        pfad = self.galerie_dateien[zeile]
        self.k_abspielen.setVisible(pfad.lower().endswith(".mp4"))
        self.k_vor.setEnabled(zeile > 0)
        self.k_nach.setEnabled(zeile + 1 < len(self.galerie_dateien))
        self.einzel_text.setText(os.path.basename(pfad))
        self.einzelbild.zeige()
        self.seiten.setCurrentIndex(2)

        def fertig(bild, fehler):
            if self._aktuelle_datei() == pfad:
                self.einzelbild.zeige(bild, "Die Datei kann nicht angezeigt werden." if fehler else "")
        self._hintergrund(lambda: zu_qimage(self._laden(pfad)), fertig)

    def _aktuelle_datei(self):
        if 0 <= self.position < len(self.galerie_dateien):
            return self.galerie_dateien[self.position]
        return None

    def _blaettern(self, richtung):
        if self.seiten.currentIndex() == 2:
            self._einzeln(self.position + richtung)

    def _abspielen(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(self._aktuelle_datei())):
            self._fehler("Es wurde kein Programm zum Abspielen des Videos gefunden.")

    def _loeschen(self):
        pfad = self._aktuelle_datei()
        if not pfad:
            return
        frage = QMessageBox(QMessageBox.Icon.Question, "Löschen",
                            f"{os.path.basename(pfad)}\n\nIn den Papierkorb verschieben?", parent=self)
        ja = frage.addButton("In den Papierkorb", QMessageBox.ButtonRole.AcceptRole)
        nein = frage.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        frage.setDefaultButton(nein)
        frage.exec()
        if frage.clickedButton() is not ja:
            return
        datei = QFile(pfad)
        if not datei.moveToTrash():
            self._fehler(f"Die Datei konnte nicht gelöscht werden: {datei.errorString()}")
            return
        self.galerie_oeffnen()

    def _ordner_oeffnen(self, ordner):
        try:
            os.makedirs(ordner, exist_ok=True)
        except OSError as fehler:
            self._fehler(f"Der Ordner kann nicht angelegt werden: {fehler}")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(ordner)):
            self._fehler(f"Der Ordner konnte nicht geöffnet werden:\n{ordner}")

    def _zur_kamera(self):
        self.galerie_nr += 1
        self.seiten.setCurrentIndex(0)

    # --- Beenden --------------------------------------------------------

    def closeEvent(self, ereignis):
        if self.fertig:
            ereignis.accept()
            return
        ereignis.ignore()
        if not self.schliesst:
            self._beenden()

    def _beenden(self):
        self.aufnahme_stoppen()
        self.schliesst = True
        self.kamera_nr += 1
        self.seiten.setCurrentIndex(0)
        self._melden("Wird beendet …\nAufnahmen und WLAN werden in Ordnung gebracht.")
        self._knoepfe()
        kamera, self.kamera = self.kamera, None
        offen, faeden = list(self.aufnahmen_offen), list(self.faeden)

        def arbeit():
            probleme = []
            if kamera:
                kamera.stop()
            for aufnahme in offen:
                aufnahme.warten()
                if aufnahme.fehler:
                    probleme.append(aufnahme.fehler)
            for faden in faeden:       # laufender WLAN-Wechsel, Fotos
                faden.join()
            try:
                self._wlan_zurueck()
            except Exception as fehler:
                probleme.append(f"Das vorherige WLAN konnte nicht wiederhergestellt werden.\n{fehler}")
            return probleme
        self._hintergrund(arbeit, self._beendet)

    def _beendet(self, probleme, fehler):
        probleme = (probleme or []) + ([str(fehler)] if fehler else [])
        if probleme:
            self._fehler("\n\n".join(probleme))
        self.fertig = True
        self.close()


def programm():
    """QApplication mit Aussehen und Symbol."""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("endoskop")
    app.setApplicationDisplayName("Endoskop")
    app.setDesktopFileName("endoskop")
    app.setStyle("Fusion")
    app.setStyleSheet(STIL)
    basis = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    app.setWindowIcon(QIcon(os.path.join(basis, "data", "endoskop.png")))
    return app


def starten(argumente):
    app = programm()
    fenster = Fenster(argumente.test, argumente.ip, argumente.protokoll)
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: fenster.close())
    fenster.show()
    if argumente.test:
        fenster.verbinden_umschalten()
    return app.exec()
