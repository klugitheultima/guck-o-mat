"""Galerie, Fotoansicht und eingebauter Videospieler."""
import os
import re
from datetime import datetime

from PIL import Image, ImageOps
from PySide6.QtCore import QFile, QPoint, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QSizePolicy,
                               QSlider, QStyledItemDelegate, QStackedWidget, QVBoxLayout, QWidget)

from . import markierungen, stil
from .aufnahme import KENNUNGEN, video_vorschau, zerlegen
from .bausteine import Bildflaeche, Dialog, Figur, knopf, text, zeit_text, zu_qimage
from .spieler import Spieler
from .werkbank import Werkbank

SEITE = 60          # so viele Aufnahmen kommen auf einmal in die Galerie
VORSCHAU, DAUER, VIDEO, DATUM, KENNUNG = (Qt.ItemDataRole.UserRole + n for n in range(5))


def ist_video(pfad):
    return pfad.lower().endswith(".mp4")


def datum_text(pfad):
    treffer = re.search(r"(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-\d\d", os.path.basename(pfad))
    if treffer:
        jahr, monat, tag, stunde, minute = treffer.groups()
        return f"{tag}.{monat}.{jahr}, {stunde}:{minute}"
    try:
        return datetime.fromtimestamp(os.path.getmtime(pfad)).strftime("%d.%m.%Y, %H:%M")
    except OSError:
        return ""


def kennung_text(pfad):
    return KENNUNGEN.get(zerlegen(pfad)[1], "")


AUTOMATISCH = ("bestes-foto", "verbessert", None)     # Fassungen eines Fotos, die beste zuerst


def fassungen_bilden(pfade):
    """Original und automatisch errechnete Fotos zusammenfassen -> [[beste Fassung, …, Original], …]"""
    gruppen = {}
    for pfad in pfade:
        stamm, kennung = zerlegen(pfad)
        allein = ist_video(pfad) or kennung not in AUTOMATISCH
        gruppen.setdefault(pfad if allein else (os.path.dirname(pfad), stamm), []).append(pfad)
    for gruppe in gruppen.values():
        if len(gruppe) > 1:
            gruppe.sort(key=lambda p: (AUTOMATISCH.index(zerlegen(p)[1]), p))
    return list(gruppen.values())


def lade_vorschau(pfad, breite=1920):
    """-> (PIL-Bild, Dauer oder None)"""
    if ist_video(pfad):
        bild, dauer = video_vorschau(pfad, breite)
        if bild is None:
            raise OSError("Video nicht lesbar")
        return bild, dauer
    with Image.open(pfad) as bild:
        return ImageOps.exif_transpose(bild).convert("RGB"), None


class Kachel(QStyledItemDelegate):
    """Vorschau mit Datum; Videos zusätzlich mit Abspielzeichen und Dauer."""

    def paint(self, maler, option, index):
        maler.save()
        maler.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        flaeche = QRectF(option.rect).adjusted(7, 7, -7, -7)
        bild = QRectF(flaeche.x(), flaeche.y(), flaeche.width(), flaeche.width() * 3 / 4)
        form = QPainterPath()
        form.addRoundedRect(bild, 10, 10)
        maler.fillPath(form, QColor("black"))
        vorschau = index.data(VORSCHAU)
        if vorschau is not None:
            maler.setClipPath(form)
            groesse = QSize(vorschau.size()).scaled(bild.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            maler.drawPixmap(QRectF(bild.center().x() - groesse.width() / 2,
                                    bild.center().y() - groesse.height() / 2,
                                    groesse.width(), groesse.height()),
                             vorschau, QRectF(vorschau.rect()))
            maler.setClipping(False)
        zustand = option.state
        if index.data(VIDEO):
            mitte, radius = bild.center(), bild.width() * 0.13
            maler.setPen(QPen(QColor(stil.KREIDE), 2.5))
            grund = QColor(stil.TIEF)
            grund.setAlpha(215)
            maler.setBrush(grund)
            maler.drawEllipse(mitte, radius, radius)
            stil.male_symbol(maler, "abspielen", stil.KREIDE,
                             QRectF(mitte.x() - radius * .55, mitte.y() - radius * .55, radius * 1.1, radius * 1.1))
            if index.data(DAUER) is not None:
                inhalt = zeit_text(round(index.data(DAUER)))
                maler.setFont(stil.schrift(15, True))
                breite = maler.fontMetrics().horizontalAdvance(inhalt) + 16
                schild = QRectF(bild.right() - breite - 8, bild.bottom() - 34, breite, 26)
                maler.setPen(Qt.PenStyle.NoPen)
                maler.drawRoundedRect(schild, 6, 6)
                maler.setPen(QColor(stil.KREIDE))
                maler.drawText(schild, Qt.AlignmentFlag.AlignCenter, inhalt)
        if index.data(KENNUNG):
            maler.setFont(stil.schrift(14, True))
            breite = maler.fontMetrics().horizontalAdvance(index.data(KENNUNG)) + 18
            schild = QRectF(bild.x() + 8, bild.y() + 8, breite, 26)
            maler.setPen(Qt.PenStyle.NoPen)
            maler.setBrush(QColor(stil.BAMBUS))
            maler.drawRoundedRect(schild, 6, 6)
            maler.setPen(QColor(stil.TIEF))
            maler.drawText(schild, Qt.AlignmentFlag.AlignCenter, index.data(KENNUNG))
        aktiv = zustand & option.state.State_Selected and zustand & option.state.State_HasFocus
        if aktiv or zustand & option.state.State_MouseOver:
            maler.setBrush(Qt.BrushStyle.NoBrush)
            maler.setPen(QPen(QColor(stil.KREIDE if aktiv else stil.MATT), 3 if aktiv else 2))
            maler.drawPath(form)
        zeile = QRectF(bild.x() + 2, bild.bottom() + 6, bild.width() - 4, 24)
        stil.male_symbol(maler, "video" if index.data(VIDEO) else "foto", stil.MATT,
                         QRectF(zeile.x(), zeile.y() + 2, 20, 20))
        maler.setFont(stil.schrift(15))
        maler.setPen(QColor(stil.KREIDE))
        maler.drawText(zeile.adjusted(28, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, index.data(DATUM))
        maler.restore()

    def sizeHint(self, _option, _index):
        return self.parent().gridSize()


class Raster(QListWidget):
    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(40)
        self.setItemDelegate(Kachel(self))
        self._teilen()

    def _teilen(self):
        # Platz für den Rollbalken immer freihalten, sonst springt das Raster hin und her.
        platz = max(200, self.width() - 24)
        breite = platz // max(1, platz // 236)
        self.setGridSize(QSize(breite, round((breite - 14) * 3 / 4) + 14 + 34))

    def resizeEvent(self, ereignis):
        self._teilen()
        super().resizeEvent(ereignis)


class Zeitleiste(QSlider):
    """Zeitleiste, die beim Anklicken direkt an die Stelle springt."""
    gesprungen = Signal(int)

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setMinimumHeight(48)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gezogen = False

    def _springen(self, ereignis):
        anteil = (ereignis.position().x() - 12) / max(1, self.width() - 24)
        self.setValue(round(self.maximum() * min(1.0, max(0.0, anteil))))
        self.gesprungen.emit(self.value())

    def mousePressEvent(self, ereignis):
        if ereignis.button() == Qt.MouseButton.LeftButton:
            self.gezogen = True
            self._springen(ereignis)

    def mouseMoveEvent(self, ereignis):
        if self.gezogen:
            self._springen(ereignis)

    def mouseReleaseEvent(self, _ereignis):
        self.gezogen = False

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        maler.setPen(Qt.PenStyle.NoPen)
        mitte, lang = self.height() / 2, self.width() - 24
        x = 12 + lang * (self.value() / self.maximum() if self.maximum() else 0)
        maler.setBrush(QColor(stil.LINIE))
        maler.drawRoundedRect(QRectF(12, mitte - 3, lang, 6), 3, 3)
        maler.setBrush(QColor(stil.KREIDE))
        maler.drawRoundedRect(QRectF(12, mitte - 3, x - 12, 6), 3, 3)
        maler.drawEllipse(QRectF(x - 9, mitte - 9, 18, 18))


class Betrachter(QWidget):
    """Ein Foto groß oder ein Video zum Abspielen."""
    zurueck = Signal()
    geloescht = Signal()
    loeschbeginn = Signal()
    bearbeiten = Signal(str, bool)     # Datei, gleich markieren

    def __init__(self, bote):
        super().__init__()
        self.bote = bote
        self.dateien, self.position = [], 0
        self.fassungen = {}            # erste Fassung -> alle Fassungen dieses Fotos
        self.gewaehlt = None           # andere Fassung als die erste
        self.bilder_gezeigt = 0        # für Tests: angekommene Videobilder
        self.player = None
        self.flaeche = Bildflaeche()
        self.flaeche.geklickt.connect(self.umschalten)
        self.titel = text("", "untertitel", False)
        self.titel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.k_spielen = knopf("", self.umschalten, None, "pause", "Abspielen oder anhalten (Leertaste)")
        self.k_spielen.setFixedWidth(64)
        self.leiste = Zeitleiste()
        self.leiste.gesprungen.connect(self._springen)
        self.zeit = text("", umbruch=False)
        self.zeit.setFont(stil.schrift(16))
        self.zeit.setMinimumWidth(104)
        self.zeit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.k_vor = knopf("", lambda: self.blaettern(-1), None, "vor", "Neuere Aufnahme (Pfeil links)")
        self.k_nach = knopf("", lambda: self.blaettern(1), None, "nach", "Ältere Aufnahme (Pfeil rechts)")
        self.k_loeschen = knopf("Löschen", self.loeschen, "umriss", "loeschen")
        self.k_bearbeiten = knopf("Bearbeiten", lambda: self.bearbeiten.emit(self.pfad, False), figur="schneiden",
                                  tipp="Kürzen, Farbe anpassen, glätten")
        self.k_markieren = knopf("Markieren", lambda: self.bearbeiten.emit(self.pfad, True), figur="markieren",
                                 tipp="Stellen einkreisen und beschriften")
        self.k_mehr = knopf("", self._menue, "umriss", "mehr", "Weitere Möglichkeiten")
        for schmal in (self.k_vor, self.k_nach, self.k_mehr):
            schmal.setFixedWidth(60)
        self.k_extern = knopf("In anderem Programm öffnen", self.extern, "haupt")

        kopf = QHBoxLayout()
        kopf.setContentsMargins(20, 12, 20, 12)
        kopf.setSpacing(12)
        kopf.addWidget(knopf("Galerie", self.zurueck.emit, None, "zurueck", "Zurück zur Galerie (Esc)"))
        kopf.addSpacing(8)
        kopf.addWidget(self.titel, 1)
        kopf.addWidget(self.k_markieren)
        kopf.addWidget(self.k_bearbeiten)
        kopf.addWidget(self.k_loeschen)
        kopf.addWidget(self.k_mehr)
        fuss = QHBoxLayout()
        fuss.setContentsMargins(20, 12, 20, 12)
        fuss.setSpacing(12)
        fuss.addWidget(self.k_vor)
        fuss.addWidget(self.k_spielen)
        fuss.addWidget(self.leiste, 1)
        fuss.addWidget(self.zeit)
        self.fuss_text = text("", "matt", False)
        self.fuss_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.wahl = QWidget()
        self.wahl_reihe = QHBoxLayout(self.wahl)
        self.wahl_reihe.setContentsMargins(0, 0, 0, 0)
        fuss.addWidget(self.wahl)
        fuss.addWidget(self.fuss_text, 1)
        fuss.addWidget(self.k_extern)
        fuss.addWidget(self.k_nach)
        aufbau = QVBoxLayout(self)
        aufbau.setContentsMargins(0, 0, 0, 0)
        aufbau.setSpacing(0)
        aufbau.addLayout(kopf)
        aufbau.addWidget(self.flaeche, 1)
        aufbau.addLayout(fuss)

    @property
    def pfad(self):
        return self.gewaehlt or self.dateien[self.position] if 0 <= self.position < len(self.dateien) else None

    def _player(self):
        if self.player is None:
            self.player = Spieler(self)
            self.player.bild.connect(self._videobild)
            self.player.geoeffnet.connect(self._zeit_zeigen)
            self.player.am_ende.connect(lambda: self._zeit_zeigen(self.player.dauer))
            self.player.zustand.connect(self._zustand)
            self.player.gescheitert.connect(self._gescheitert)
        return self.player

    def _gruppe(self):
        return self.fassungen.get(self.dateien[self.position], [self.pfad])

    def _wahl_aufbauen(self):
        while self.wahl_reihe.count():
            self.wahl_reihe.takeAt(0).widget().deleteLater()
        gruppe = self._gruppe()
        for pfad in gruppe if len(gruppe) > 1 else ():
            neu = knopf(kennung_text(pfad) or "Original", lambda p=pfad: self.zeige_fassung(p), "filter")
            neu.setCheckable(True)
            neu.setChecked(pfad == self.pfad)
            self.wahl_reihe.addWidget(neu)
        self.wahl.setVisible(len(gruppe) > 1)

    def zeige_fassung(self, pfad):
        self.zeige(self.dateien, self.position, pfad)

    def zeige(self, dateien, position, fassung=None):
        self.anhalten()
        self.gewaehlt = fassung
        self.dateien, self.position = dateien, position
        pfad = self.pfad
        video = ist_video(pfad)
        self.titel.setText(datum_text(pfad) + (f", {kennung_text(pfad)}" if kennung_text(pfad) else ""))
        self._wahl_aufbauen()
        self.k_bearbeiten.setVisible(video)
        self.k_vor.setEnabled(position > 0)
        self.k_nach.setEnabled(position + 1 < len(dateien))
        self._spielleiste(video)
        self.fuss_text.setText(f"{position + 1} von {len(dateien)}")
        self.flaeche.zeige()
        self.bilder_gezeigt = 0
        if video:
            self.leiste.setRange(0, 0)
            self.zeit.setText("00:00 / 00:00")
            player = self._player()
            player.lade(pfad)
            player.start()
            return

        def fertig(bild, fehler):
            if self.pfad == pfad:
                self.flaeche.zeige(bild, "Das Foto lässt sich nicht öffnen. "
                                         "Die Datei ist vermutlich beschädigt." if fehler else "")
        self.bote.hintergrund(lambda: zu_qimage(lade_vorschau(pfad)[0]), fertig)

    def _spielleiste(self, sichtbar, extern=False):
        for teil in (self.k_spielen, self.leiste, self.zeit):
            teil.setVisible(sichtbar)
        self.fuss_text.setVisible(not sichtbar and not extern)
        self.k_extern.setVisible(extern)

    def _videobild(self, bild, _zeit):
        if self.pfad and ist_video(self.pfad):
            self.bilder_gezeigt += 1
            self.flaeche.zeige(bild)
            self._zeit_zeigen()

    def _zeit_zeigen(self, stelle=None):
        dauer = self.player.dauer
        stelle = self.player.stelle if stelle is None else stelle
        self.leiste.setRange(0, round(dauer * 1000))
        if not self.leiste.gezogen:
            self.leiste.setValue(round(stelle * 1000))
        self.zeit.setText(f"{zeit_text(stelle)} / {zeit_text(round(dauer))}")

    def _zustand(self, *_):
        self.k_spielen.setIcon(stil.symbol("pause" if self.player.laeuft else "abspielen"))

    def _springen(self, stelle):
        self.player.springe(stelle / 1000)

    def _gescheitert(self, meldung):
        if not self.pfad or not ist_video(self.pfad):
            return
        self._spielleiste(False, extern=True)
        self.flaeche.zeige(None, "Das Video lässt sich hier nicht abspielen. Vielleicht klappt es "
                                 f"in einem anderen Programm.\n\n({meldung})")

    def umschalten(self):
        if self.player is None or not self.leiste.isVisible():
            return
        if self.player.laeuft:
            self.player.pause()
        else:
            self.player.start()

    def anhalten(self):
        if self.player:
            self.player.entladen()

    def blaettern(self, richtung):
        if 0 <= self.position + richtung < len(self.dateien):
            self.zeige(self.dateien, self.position + richtung)

    def _menue(self):
        menue = QMenu(self)
        menue.addAction("In anderem Programm öffnen", self.extern)
        menue.addAction("Ordner öffnen", lambda: oeffne_ordner(self, os.path.dirname(self.pfad)))
        menue.exec(self.k_mehr.mapToGlobal(QPoint(self.k_mehr.width() - menue.sizeHint().width(),
                                                  self.k_mehr.height() + 4)))

    def extern(self):
        if self.player:
            self.player.pause()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(self.pfad)):
            Dialog(self, "Kein Programm gefunden",
                   f"Für diese Datei ist kein Programm eingerichtet. Du findest sie hier:\n{self.pfad}").waehlen()

    def loeschen(self):
        pfad = self.pfad
        if not pfad:
            return
        if self.player:
            self.player.pause()
        gruppe = self._gruppe()
        if len(gruppe) > 1:
            wahl = Dialog(self, "Foto löschen?",
                          f"Vom Foto vom {datum_text(pfad)} gibt es {len(gruppe)} Fassungen.",
                          (("Alle Fassungen in den Papierkorb", "rot"),
                           (f"Nur „{kennung_text(pfad) or 'Original'}“ in den Papierkorb", None),
                           ("Behalten", "umriss"))).waehlen()
            weg = {0: list(gruppe), 1: [pfad]}.get(wahl)
        else:
            art = "Video" if ist_video(pfad) else "Foto"
            wahl = Dialog(self, f"{art} löschen?", f"Das {art} vom {datum_text(pfad)} kommt in den Papierkorb.",
                          (("In den Papierkorb", "rot"), ("Behalten", None))).waehlen()
            weg = [pfad] if wahl == 0 else None
        if not weg:
            return
        self.anhalten()
        self.k_loeschen.setEnabled(False)
        self.loeschbeginn.emit()
        self._wegwerfen(weg, 25)

    def _wegwerfen(self, pfade, versuche):
        """Unter Windows gibt die Vorschau die Datei erst etwas später frei, darum mehrere Versuche."""
        pfad = pfade[0]
        datei = QFile(pfad)
        if not datei.moveToTrash() and os.path.exists(pfad):
            if versuche > 1:
                QTimer.singleShot(200, self, lambda: self._wegwerfen(pfade, versuche - 1))
                return
            Dialog(self, "Löschen hat nicht geklappt",
                   "Vielleicht ist die Datei noch in einem anderen Programm offen. Schließe es und versuche es "
                   f"noch einmal.\n\n{datei.errorString()}\n{pfad}").waehlen()
        else:
            try:
                markierungen.loeschen(pfad)
            except markierungen.MarkierungsFehler as fehler:
                print(fehler)
            if len(pfade) > 1:
                self._wegwerfen(pfade[1:], 25)
                return
        self.k_loeschen.setEnabled(True)
        self.geloescht.emit()


def oeffne_ordner(eltern, ordner):
    try:
        os.makedirs(ordner, exist_ok=True)
        offen = QDesktopServices.openUrl(QUrl.fromLocalFile(ordner))
    except OSError:
        offen = False
    if not offen:
        Dialog(eltern, "Der Ordner lässt sich nicht öffnen", f"Er liegt hier:\n{ordner}").waehlen()


class Galerie(QWidget):
    zurueck = Signal()

    def __init__(self, bote, foto_ordner, video_ordner, offene_dateien):
        super().__init__()
        self.bote, self.foto_ordner, self.video_ordner = bote, foto_ordner, video_ordner
        self.offene_dateien = offene_dateien   # laufende Aufnahmen, noch nicht abspielbar
        self.alle, self.dateien = [], []
        self.filter = "alle"
        self.nummer = 0

        self.raster = Raster()
        self.raster.itemClicked.connect(self._oeffnen)
        self.raster.verticalScrollBar().valueChanged.connect(self._nachladen)
        self.leer = text("", "matt")
        self.leer.setFont(stil.schrift(20))
        self.leer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.inhalt = QStackedWidget()
        self.inhalt.addWidget(self.raster)
        leer = QWidget()
        mitte = QVBoxLayout(leer)
        mitte.addStretch(1)
        if stil.figur_da("leer"):
            mitte.addWidget(Figur("leer", 220), 0, Qt.AlignmentFlag.AlignHCenter)
        mitte.addWidget(self.leer)
        mitte.addStretch(2)
        self.inhalt.addWidget(leer)
        self.aufnahme_text = QLabel()
        self.aufnahme_text.setStyleSheet(f"background: {stil.ROT_FLAECHE}; border-radius: 8px; padding: 6px 12px; "
                                         "font-size: 16px; font-weight: 600;")
        self.aufnahme_text.hide()
        kopf = QHBoxLayout()
        kopf.setSpacing(8)
        kopf.addWidget(knopf("Kamera", self.zurueck.emit, None, "zurueck", "Zurück zum Livebild (Esc)"))
        kopf.addSpacing(12)
        kopf.addWidget(text("Galerie", "titel", False))
        kopf.addSpacing(16)
        gruppe = QButtonGroup(self)
        self.k_filter = {}
        for art, name in (("alle", "Alle"), ("foto", "Fotos"), ("video", "Videos")):
            neu = knopf(name, lambda a=art: self.filtern(a), "filter")
            neu.setCheckable(True)
            gruppe.addButton(neu)
            self.k_filter[art] = neu
            kopf.addWidget(neu)
        self.k_filter["alle"].setChecked(True)
        kopf.addStretch(1)
        kopf.addWidget(self.aufnahme_text)
        self.k_ordner = knopf("Ordner öffnen", self._ordner_menue, "umriss", "ordner")
        kopf.addWidget(self.k_ordner)
        liste = QWidget()
        aufbau = QVBoxLayout(liste)
        aufbau.setContentsMargins(20, 12, 8, 0)
        kopf.setContentsMargins(0, 0, 12, 4)
        aufbau.addLayout(kopf)
        aufbau.addWidget(self.inhalt, 1)

        self.betrachter = Betrachter(bote)
        self.betrachter.zurueck.connect(self.zeige_liste)
        self.betrachter.geloescht.connect(self._geloescht)
        self.betrachter.loeschbeginn.connect(self._vorschau_anhalten)
        self.stapel = QStackedWidget()
        self.stapel.addWidget(liste)
        self.stapel.addWidget(self.betrachter)
        self.werkbank = Werkbank(bote)
        self.werkbank.zurueck.connect(self._werkbank_zu)
        self.werkbank.gespeichert.connect(self._werkbank_fertig)
        self.betrachter.bearbeiten.connect(self._werkbank_auf)
        self.stapel.addWidget(self.werkbank)
        ganz = QVBoxLayout(self)
        ganz.setContentsMargins(0, 0, 0, 0)
        ganz.addWidget(self.stapel)

    @property
    def im_betrachter(self):
        return self.stapel.currentIndex() == 1

    def _vorschau_anhalten(self):
        self.nummer += 1

    def _geloescht(self):
        if self.stapel.currentIndex() != 2:
            self.neu_laden()

    @property
    def in_werkbank(self):
        return self.stapel.currentIndex() == 2

    @property
    def speichert(self):
        return self.werkbank.abbruch is not None

    def _werkbank_auf(self, pfad, markieren):
        self.betrachter.anhalten()
        self.stapel.setCurrentIndex(2)
        self.werkbank.oeffne(pfad, markieren)
        self.window().setFocus()

    def _werkbank_zu(self):
        self.stapel.setCurrentIndex(1)
        self.betrachter.zeige(self.betrachter.dateien, self.betrachter.position, self.betrachter.gewaehlt)
        self.window().setFocus()

    def _werkbank_fertig(self, ziel):
        """Das neue Video gleich zeigen, in der Liste steht es vorn."""
        self.neu_laden()
        self.zeige_datei(ziel)

    def zeige_datei(self, pfad):
        erste = next((e for e, gruppe in self.betrachter.fassungen.items() if pfad in gruppe), pfad)
        if erste not in self.dateien:
            self.k_filter["alle"].setChecked(True)
            self.filtern("alle")
        if erste in self.dateien:
            self.stapel.setCurrentIndex(1)
            self.betrachter.zeige(self.dateien, self.dateien.index(erste), pfad)
            self.window().setFocus()

    def anhalten(self):
        self.betrachter.anhalten()
        if not self.speichert:
            self.werkbank.anhalten()

    def neu_laden(self):
        self.betrachter.anhalten()
        gefunden, offen = [], self.offene_dateien()
        for ordner, endungen in ((self.foto_ordner, (".jpg", ".jpeg", ".png")),
                                 (self.video_ordner, (".mp4",))):
            try:
                with os.scandir(ordner) as eintraege:
                    gefunden += [(e.stat().st_mtime, e.path) for e in eintraege
                                 if e.name.lower().endswith(endungen) and e.path not in offen and e.stat().st_size]
            except OSError:
                pass
        gruppen = fassungen_bilden(pfad for _, pfad in sorted(gefunden, reverse=True))
        self.alle = [gruppe[0] for gruppe in gruppen]
        self.betrachter.fassungen = {gruppe[0]: gruppe for gruppe in gruppen}
        videos = sum(map(ist_video, self.alle))
        for art, name, anzahl in (("alle", "Alle", len(self.alle)), ("foto", "Fotos", len(self.alle) - videos),
                                  ("video", "Videos", videos)):
            self.k_filter[art].setText(f"{name}  {anzahl}")
        self.filtern(self.filter)
        self.zeige_liste()

    def filtern(self, art):
        self.filter = art
        self.nummer += 1
        self.dateien = [p for p in self.alle if art == "alle" or ist_video(p) == (art == "video")]
        self.raster.clear()
        self.raster.scrollToTop()
        self.inhalt.setCurrentIndex(0 if self.dateien else 1)
        self.leer.setText({"alle": "Hier landen deine Fotos und Videos.\nNoch ist nichts da.",
                           "foto": "Noch keine Fotos.", "video": "Noch keine Videos."}[art])
        self._mehr()

    def _nachladen(self, wert):
        if wert >= self.raster.verticalScrollBar().maximum() - 200:
            self._mehr()

    def _mehr(self):
        start = self.raster.count()
        neu = self.dateien[start:start + SEITE]
        if not neu:
            return
        for pfad in neu:
            eintrag = QListWidgetItem()
            video = ist_video(pfad)
            eintrag.setData(VIDEO, video)
            eintrag.setData(DATUM, datum_text(pfad))
            eintrag.setData(KENNUNG, kennung_text(pfad))
            eintrag.setData(Qt.ItemDataRole.AccessibleTextRole,
                            ("Video, " if video else "Foto, ") + datum_text(pfad))
            self.raster.addItem(eintrag)
        nummer = self.nummer
        self.bote.hintergrund(lambda: self._vorschau_schleife(nummer, start, neu))

    def _vorschau_schleife(self, nummer, start, dateien):
        for zeile, pfad in enumerate(dateien, start):
            if nummer != self.nummer:
                return
            try:
                bild, dauer = lade_vorschau(pfad, 520)
                bild.thumbnail((520, 390))
                fertig = zu_qimage(bild)
            except Exception:
                continue
            self.bote.senden(lambda z=zeile, b=fertig, d=dauer: self._vorschau(nummer, z, b, d))

    def _vorschau(self, nummer, zeile, bild, dauer):
        eintrag = self.raster.item(zeile) if nummer == self.nummer else None
        if eintrag:
            eintrag.setData(VORSCHAU, QPixmap.fromImage(bild))
            eintrag.setData(DAUER, dauer)

    def _oeffnen(self, eintrag):
        zeile = self.raster.row(eintrag)
        if 0 <= zeile < len(self.dateien):
            self.stapel.setCurrentIndex(1)
            self.betrachter.zeige(self.dateien, zeile)
            self.window().setFocus()

    def oeffne_auswahl(self):
        if self.raster.currentItem():
            self._oeffnen(self.raster.currentItem())

    def zeige_liste(self):
        self.betrachter.anhalten()
        self.stapel.setCurrentIndex(0)
        self.raster.setFocus()

    def zeige_aufnahme(self, inhalt):
        self.aufnahme_text.setText(inhalt)
        self.aufnahme_text.setVisible(bool(inhalt))

    def _ordner_menue(self):
        menue = QMenu(self)
        menue.addAction("Fotos", lambda: oeffne_ordner(self, self.foto_ordner))
        menue.addAction("Videos", lambda: oeffne_ordner(self, self.video_ordner))
        menue.exec(self.k_ordner.mapToGlobal(QPoint(0, self.k_ordner.height() + 4)))
