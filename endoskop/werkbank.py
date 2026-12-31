"""Nachbearbeiten: Videos schneiden, Farbe anpassen, glätten; Fotos und Videos markieren.

Gespeichert wird immer eine neue Datei, Bearbeitung und Markierungen zusammen in einem Durchgang."""
import copy
import os
import threading
import time

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PIL import Image, ImageOps
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QProgressBar, QScrollArea, QSlider, QStackedWidget, QVBoxLayout,
                               QWidget)

from . import markierungen as mk
from . import stil
from . import video_nachbearbeitung as bearbeitung
from .aufnahme import ableger_datei
from .bausteine import Dialog, Regler, Schalter, knopf, text, zu_pil, zu_qimage
from .markierfeld import Markierfeld, Zeichenflaeche
from .spieler import Spieler
from .verfolgung import Abgebrochen, Spuren, verfolgen


GRIFF = 24
KUERZESTE = 0.2


def genaue_zeit(sekunden):
    minuten, rest = divmod(max(0.0, sekunden), 60)
    return f"{int(minuten):02d}:{rest:04.1f}".replace(".", ",")


class Filmstreifen(QWidget):
    """Zeitleiste aus Vorschaubildern mit zwei Griffen für Anfang und Ende."""
    geaendert = Signal(float)          # Griff bewegt: Zeit zum Anzeigen
    gesprungen = Signal(float)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(76)
        self.setMouseTracking(True)
        self.setAccessibleName("Zeitleiste mit Anfang und Ende")
        self.leeren()

    def leeren(self):
        self.bilder = []
        self.bereiche = None           # (Farbe, [(von, bis)]): wo die gewählte Markierung zu sehen ist
        self.dauer = self.anfang = self.ende = self.stelle = 0.0
        self.bilddauer = 1 / 30
        self.griff = None              # zuletzt benutzter Griff, für die Pfeiltasten
        self.gezogen = None
        self.update()

    def setze_dauer(self, dauer):
        if dauer > 0 and abs(dauer - self.dauer) > 0.001:
            if not self.dauer or self.ende >= self.dauer:
                self.ende = dauer
            self.dauer = dauer
            self.update()

    def setze_stelle(self, stelle):
        self.stelle = stelle
        self.update()

    def _breite(self):
        return max(1, self.width() - 2 * GRIFF)

    def _x(self, zeit):
        return GRIFF + self._breite() * (zeit / self.dauer if self.dauer else 0)

    def _zeit(self, x):
        return min(self.dauer, max(0.0, (x - GRIFF) / self._breite() * self.dauer))

    def setze_griff(self, griff, zeit):
        luecke = min(KUERZESTE, self.dauer)
        if griff == "anfang":
            self.anfang = min(max(0.0, zeit), self.ende - luecke)
            zeit = self.anfang
        else:
            self.ende = max(min(self.dauer, zeit), self.anfang + luecke)
            zeit = max(0.0, self.ende - self.bilddauer)      # letztes Bild, das im Video bleibt
        self.griff = griff
        self.update()
        self.geaendert.emit(zeit)

    def schritt(self, richtung):
        """Pfeiltaste: ein Bild weiter, am zuletzt benutzten Griff oder an der Abspielstelle."""
        if self.griff:
            self.setze_griff(self.griff, getattr(self, self.griff) + richtung * self.bilddauer)
        else:
            self.gesprungen.emit(min(self.dauer, max(0.0, self.stelle + richtung * self.bilddauer)))

    def _treffer(self, x):
        anfang, ende = self._x(self.anfang), self._x(self.ende)
        # Griffe liegen außerhalb des behaltenen Teils, etwas Spiel für dicke Finger.
        if anfang - GRIFF - 6 <= x <= anfang + 6:
            return "anfang"
        if ende - 6 <= x <= ende + GRIFF + 6:
            return "ende"
        return None

    def mousePressEvent(self, ereignis):
        if ereignis.button() != Qt.MouseButton.LeftButton or not self.dauer:
            return
        x = ereignis.position().x()
        self.gezogen = self._treffer(x) or "stelle"
        if self.gezogen == "stelle":
            self.griff = None
            self.gesprungen.emit(self._zeit(x))
        else:
            self.griff = self.gezogen
            self.versatz = x - self._x(getattr(self, self.griff))
        self.update()

    def mouseMoveEvent(self, ereignis):
        x = ereignis.position().x()
        if self.gezogen == "stelle":
            self.gesprungen.emit(self._zeit(x))
        elif self.gezogen:
            self.setze_griff(self.gezogen, self._zeit(x - self.versatz))
        else:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._treffer(x)
                           else Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, _ereignis):
        self.gezogen = None
        self.update()

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        streifen = QRectF(GRIFF, 6, self._breite(), self.height() - 12)
        maler.fillRect(streifen, QColor("black"))
        if self.bilder:
            breite = streifen.width() / len(self.bilder)
            for nummer, bild in enumerate(self.bilder):
                ziel = QRectF(streifen.x() + nummer * breite, streifen.y(), breite + 1, streifen.height())
                # Mitte des Vorschaubildes füllend zeigen
                faktor = max(ziel.width() / bild.width(), ziel.height() / bild.height())
                b, h = ziel.width() / faktor, ziel.height() / faktor
                maler.drawPixmap(ziel, bild, QRectF((bild.width() - b) / 2, (bild.height() - h) / 2, b, h))
        if not self.dauer:
            return
        anfang, ende = self._x(self.anfang), self._x(self.ende)
        dunkel = QColor(stil.TIEF)
        dunkel.setAlpha(205)
        maler.fillRect(QRectF(streifen.x(), streifen.y(), anfang - streifen.x(), streifen.height()), dunkel)
        maler.fillRect(QRectF(ende, streifen.y(), streifen.right() - ende, streifen.height()), dunkel)
        maler.setPen(Qt.PenStyle.NoPen)
        for name, x in (("anfang", anfang - GRIFF), ("ende", ende)):
            maler.setBrush(QColor(stil.BAMBUS_AUF if self.griff == name else stil.BAMBUS))
            form = QPainterPath()
            form.addRoundedRect(QRectF(x, 2, GRIFF, self.height() - 4), 7, 7)
            maler.drawPath(form)
            maler.setBrush(QColor(stil.TIEF))
            for strich in (-4, 2):
                maler.drawRoundedRect(QRectF(x + GRIFF / 2 + strich, self.height() / 2 - 11, 2.5, 22), 1, 1)
        maler.setBrush(QColor(stil.BAMBUS))
        maler.drawRect(QRectF(anfang, 2, ende - anfang, 4))
        maler.drawRect(QRectF(anfang, self.height() - 6, ende - anfang, 4))
        for von, bis in self.bereiche[1] if self.bereiche else ():
            maler.setBrush(QColor(stil.TIEF))
            maler.drawRoundedRect(QRectF(self._x(von), self.height() - 21, self._x(bis) - self._x(von), 11), 4, 4)
            maler.setBrush(QColor(self.bereiche[0]))
            maler.drawRoundedRect(QRectF(self._x(von) + 2, self.height() - 19, self._x(bis) - self._x(von) - 4, 7), 3, 3)
        x = self._x(min(self.stelle, self.dauer))
        maler.setBrush(QColor(stil.TIEF))
        maler.drawRect(QRectF(x - 2.5, 0, 5, self.height()))
        maler.setBrush(QColor(stil.KREIDE))
        maler.drawRect(QRectF(x - 1.5, 0, 3, self.height()))


class Farbfeld(QWidget):
    """Einfache Regler für ein ganzes Video."""
    geaendert = Signal()

    def __init__(self):
        super().__init__()
        aufbau = QVBoxLayout(self)
        aufbau.setContentsMargins(0, 0, 0, 0)
        aufbau.setSpacing(4)
        self.schwarzweiss = Schalter("Schwarz-Weiß", self._geschaltet, "schwarzweiss")
        aufbau.addWidget(self.schwarzweiss)
        self.regler = {}
        for name, wort in (("helligkeit", "Helligkeit"), ("kontrast", "Kontrast"), ("farbe", "Farbe"),
                           ("waerme", "Wärme")):
            self.regler[name] = Regler(wort)
            self.regler[name].geaendert.connect(self.geaendert)
            aufbau.addWidget(self.regler[name])
        aufbau.addSpacing(6)
        self.glaetten = Schalter("Video glätten", lambda _: self.geaendert.emit(), "glaetten",
                                 "Wirkt erst im fertigen Video")
        aufbau.addWidget(self.glaetten)

    def _geschaltet(self, an):
        for name in ("farbe", "waerme"):
            self.regler[name].setEnabled(not an)
        self.geaendert.emit()

    def werte(self):
        return dict({name: regler.wert for name, regler in self.regler.items()},
                    schwarzweiss=self.schwarzweiss.isChecked(),
                    glaetten="mittel" if self.glaetten.isChecked() else None)

    def zuruecksetzen(self):
        self.schwarzweiss.setChecked(False)
        self.glaetten.setChecked(False)
        for regler in self.regler.values():
            regler.setze(50)


class Werkbank(QWidget):
    zurueck = Signal()
    gespeichert = Signal(str)

    def __init__(self, bote):
        super().__init__()
        self.bote = bote
        self.pfad = None
        self.roh = None                # letztes Videobild ohne Bearbeitung
        self.abbruch = None            # gesetzt, solange gespeichert wird
        self.gemeldet = 0.0
        self.player = Spieler(self)
        self.player.bild.connect(self._videobild)
        self.player.geoeffnet.connect(self._dauer)
        self.player.zustand.connect(self._zustand)
        self.player.am_ende.connect(lambda: self.player.springe(self.streifen.anfang))
        self.player.gescheitert.connect(self._gescheitert)

        self.flaeche = Zeichenflaeche()
        self.flaeche.geklickt.connect(self.umschalten)
        self.streifen = Filmstreifen()
        self.streifen.geaendert.connect(self._griff)
        self.streifen.gesprungen.connect(self._springen)
        self.farbe = Farbfeld()
        self.farbe.geaendert.connect(self._neu_zeichnen)
        self.marken = Markierfeld(self.flaeche)
        self.marken.geaendert.connect(self._marken_geaendert)
        self.marken.zeichnen_beginnt.connect(self.player.pause)
        self.marken.zeige_zeit.connect(self._springen)
        self.marken.verfolgen.connect(self.verfolgen)
        self.video = True

        self.k_zurueck = knopf("Zurück", self.schliessen, None, "zurueck", "Ohne Speichern zurück (Esc)")
        self.titel = text("Video bearbeiten", "untertitel", False)
        self.k_speichern = knopf("Als neues Video speichern", self.speichern, "haupt")
        self.balken = QProgressBar()
        self.balken.setRange(0, 100)
        self.balken.setFixedWidth(250)
        self.k_abbrechen = knopf("Abbrechen", self.abbrechen, "umriss")
        kopf = QHBoxLayout()
        kopf.setContentsMargins(20, 12, 20, 12)
        kopf.setSpacing(12)
        kopf.addWidget(self.k_zurueck)
        kopf.addSpacing(8)
        kopf.addWidget(self.titel, 1)
        for teil in (self.k_speichern, self.balken, self.k_abbrechen):
            kopf.addWidget(teil)

        self.k_spielen = knopf("", self.umschalten, None, "abspielen", "Abspielen oder anhalten (Leertaste)")
        self.k_spielen.setFixedWidth(64)
        self.k_anfang = knopf("Anfang hier", lambda: self._griff_hier("anfang"), None, None,
                              "Alles davor fällt weg")
        self.k_ende = knopf("Ende hier", lambda: self._griff_hier("ende"), None, None, "Alles danach fällt weg")
        self.k_ruhig = knopf("Ruhige Stelle", self._ruhige_stelle, None, None,
                             "Schlägt den ruhigsten Teil des Videos als Ausschnitt vor")
        self.suche = None              # gesetzt, solange die ruhige Stelle gesucht wird
        self.laenge = text("", umbruch=False)
        self.laenge.setFont(stil.schrift(18, True))
        unten = QHBoxLayout()
        unten.setSpacing(10)
        unten.addWidget(self.k_spielen)
        unten.addWidget(self.k_anfang)
        unten.addWidget(self.k_ende)
        unten.addWidget(self.k_ruhig)
        unten.addStretch(1)
        unten.addWidget(self.laenge)
        self.zeitfeld = QWidget()
        zeit = QVBoxLayout(self.zeitfeld)
        zeit.setContentsMargins(12, 10, 12, 14)
        zeit.setSpacing(10)
        zeit.addWidget(self.streifen)
        zeit.addLayout(unten)
        links = QVBoxLayout()
        links.setSpacing(0)
        links.addWidget(self.flaeche, 1)
        links.addWidget(self.zeitfeld)

        self.seite = QStackedWidget()
        self.seite.addWidget(self._feld_farbe())
        self.seite.addWidget(rollfeld(self.marken))
        self.k_seiten = []
        self.reiter = QWidget()
        self.reiter.setObjectName("feld")
        self.reiter.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        reiter = QHBoxLayout(self.reiter)
        reiter.setContentsMargins(12, 10, 12, 0)
        reiter.setSpacing(6)
        gruppe = QButtonGroup(self)
        for nummer, wort in enumerate(("Bearbeiten", "Markieren")):
            neu = knopf(wort, lambda n=nummer: self.zeige_seite(n), "filter")
            neu.setCheckable(True)
            gruppe.addButton(neu)
            self.k_seiten.append(neu)
            reiter.addWidget(neu, 1)
        rechts = QVBoxLayout()
        rechts.setSpacing(0)
        rechts.addWidget(self.reiter)
        rechts.addWidget(self.seite, 1)
        haupt = QHBoxLayout()
        haupt.setSpacing(0)
        haupt.addLayout(links, 1)
        haupt.addLayout(rechts)
        aufbau = QVBoxLayout(self)
        aufbau.setContentsMargins(0, 0, 0, 0)
        aufbau.setSpacing(0)
        aufbau.addLayout(kopf)
        aufbau.addLayout(haupt, 1)
        self._knoepfe()

    def _feld_farbe(self):
        innen = QWidget()
        innen.setObjectName("feld")
        innen.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        aufbau = QVBoxLayout(innen)
        aufbau.setContentsMargins(12, 12, 12, 12)
        aufbau.addWidget(self.farbe)
        aufbau.addStretch(1)
        self.k_neutral = knopf("Zurücksetzen", self.zuruecksetzen, "umriss", None, "Alles wieder wie im Original")
        aufbau.addWidget(self.k_neutral)
        return rollfeld(innen)

    # --- Öffnen und Schließen ---

    def zeige_seite(self, nummer):
        self.marken.text_fertig()
        self.seite.setCurrentIndex(nummer)
        self.k_seiten[nummer].setChecked(True)
        self.flaeche.feld = self.marken if nummer else None
        self.flaeche.unsetCursor()
        self._bereiche_zeigen()

    def oeffne(self, pfad, markieren=False):
        self.pfad, self.roh = pfad, None
        self.video = pfad.lower().endswith(".mp4")
        self.titel.setText("Video bearbeiten" if self.video else "Foto markieren")
        self.zeitfeld.setVisible(self.video)
        self.reiter.setVisible(self.video)
        self.marken.oeffne(pfad, self.video)
        self.zeige_seite(1 if markieren or not self.video else 0)
        self.farbe.zuruecksetzen()
        self.streifen.leeren()
        self.flaeche.zeige()
        self.laenge.setText("")
        self._knoepfe()
        if not self.video:
            self._foto_laden(pfad)
            return
        self.marken.spuren = Spuren.laden(pfad)
        self.marken._auffrischen()
        self.player.lade(pfad)

        def fertig(bilder, _fehler):
            if self.pfad == pfad and bilder:
                self.streifen.bilder = [QPixmap.fromImage(zu_qimage(b)) for b in bilder]
                self.streifen.update()
        self.bote.hintergrund(lambda: bearbeitung.streifen(pfad, 14, 64), fertig)

    def _foto_laden(self, pfad):
        def laden():
            with Image.open(pfad) as bild:
                return zu_qimage(ImageOps.exif_transpose(bild))

        def fertig(bild, fehler):
            if self.pfad == pfad:
                self.roh = bild
                self.flaeche.zeige(bild, "Das Foto lässt sich nicht öffnen. Die Datei ist vermutlich beschädigt."
                                   if fehler else "")
                self._knoepfe()
        self.bote.hintergrund(laden, fertig)

    def schliessen(self):
        if self.marken.schreibt or self.marken.werkzeug:
            self.marken.text_fertig()      # Esc beendet zuerst das Schreiben oder Zeichnen
            if self.marken.werkzeug:
                self.marken.waehle_werkzeug(self.marken.werkzeug)
        elif self.abbruch is None:
            self.anhalten()
            self.zurueck.emit()

    def anhalten(self):
        self.marken.text_fertig()
        self.pfad = None
        self._suche_beenden()
        self.player.entladen()

    # --- Abspielen ---

    def _dauer(self):
        self.streifen.bilddauer = self.player.bilddauer
        self.streifen.setze_dauer(self.player.dauer)
        self._laenge_zeigen()
        self._knoepfe()

    def _zustand(self, *_):
        self.k_spielen.setIcon(stil.symbol("pause" if self.player.laeuft else "abspielen"))

    def _videobild(self, bild, zeit):
        if self.player.laeuft and zeit >= self.streifen.ende - self.streifen.bilddauer / 2:
            self.player.pause()        # nur der behaltene Teil läuft
            self.player.springe(self.streifen.anfang)
            return
        self.roh = bild
        self.streifen.setze_stelle(zeit)
        self.marken.setze_zeit(zeit)
        self._neu_zeichnen()

    def _bearbeitung(self):
        ende = None if self.streifen.ende >= self.streifen.dauer else self.streifen.ende
        return bearbeitung.Bearbeitung(anfang=self.streifen.anfang, ende=ende, **self.farbe.werte())

    def _neu_zeichnen(self):
        if self.roh is None or not self.video:
            return
        bild = self.roh
        # Größer als die Fläche rechnet die Vorschau nicht, sonst ruckeln große Videos.
        if bild.width() > 1.3 * max(640, self.flaeche.width()):
            bild = bild.scaledToWidth(max(640, self.flaeche.width()))
        self.flaeche.zeige(zu_qimage(bearbeitung.bild_anwenden(zu_pil(bild), self._bearbeitung())))
        self._knoepfe()

    def umschalten(self):
        if self.pfad is None or self.abbruch or not self.streifen.dauer:
            return
        if self.player.laeuft:
            self.player.pause()
            return
        # Am Ende oder außerhalb der Auswahl: von vorn
        if not self.streifen.anfang <= self.streifen.stelle < self.streifen.ende - 2 * self.streifen.bilddauer:
            self.player.springe(self.streifen.anfang)
        self.player.start()

    def _marken_geaendert(self):
        self._bereiche_zeigen()
        self._knoepfe()

    def _bereiche_zeigen(self):
        self.streifen.bereiche = self.marken.zeitbereiche() if self.seite.currentIndex() else None
        self.streifen.update()

    def loeschtaste(self):
        if self.seite.currentIndex() and not self.abbruch:
            self.marken.loeschen()

    def rueckgaengig(self):
        if self.seite.currentIndex() and not self.abbruch:
            self.marken.rueckgaengig()

    def _springen(self, zeit):
        self.player.pause()
        self.player.springe(zeit)

    def _griff(self, zeit):
        self._springen(zeit)
        self._laenge_zeigen()
        self._knoepfe()

    def _griff_hier(self, griff):
        zeit = self.streifen.stelle
        self.streifen.setze_griff(griff, zeit if griff == "anfang" else zeit + self.streifen.bilddauer)

    def _ruhige_stelle(self):
        pfad, abbruch = self.pfad, threading.Event()
        self.suche = abbruch
        self.k_ruhig.setText("Suche …")
        self.k_ruhig.setEnabled(False)

        def fertig(teil, _fehler):
            if self.suche is not abbruch:
                return
            self._suche_beenden()
            if teil is None:
                self.laenge.setText("Keine Stelle ist deutlich ruhiger")
                return
            self.streifen.anfang, self.streifen.ende = teil
            self.streifen.griff = None
            self._griff(teil[0])
            self.streifen.update()
        self.bote.hintergrund(lambda: bearbeitung.ruhiger_teil(pfad, abbruch), fertig)

    def _suche_beenden(self):
        if self.suche:
            self.suche.set()
        self.suche = None
        self.k_ruhig.setText("Ruhige Stelle")
        self.k_ruhig.setEnabled(True)

    def _laenge_zeigen(self):
        s = self.streifen
        if s.ende - s.anfang < s.dauer - 0.001:
            self.laenge.setText(f"Bleibt: {genaue_zeit(s.ende - s.anfang)} von {genaue_zeit(s.dauer)}")
        else:
            self.laenge.setText(f"Länge: {genaue_zeit(s.dauer)}")

    def pfeil(self, richtung):
        if self.abbruch or not self.streifen.dauer:
            return
        ziel = self.window().focusWidget()
        if isinstance(ziel, QSlider):
            ziel.setValue(ziel.value() + richtung)
        else:
            self.player.pause()
            self.streifen.schritt(richtung)

    # --- Speichern ---

    @property
    def geaendert(self):
        return self.video and bool(self.streifen.dauer) and self._bearbeitung() != bearbeitung.Bearbeitung()

    def _knoepfe(self):
        speichert = self.abbruch is not None
        self.k_speichern.setVisible(not speichert)
        self.balken.setVisible(speichert)
        self.k_abbrechen.setVisible(speichert)
        aenderung = self.geaendert
        self.k_neutral.setEnabled(aenderung)
        marken = bool(self.marken.marken)
        self.k_speichern.setText("Mit Markierungen speichern" if marken or not self.video else "Als neues Video speichern")
        aenderung = self.roh is not None and (aenderung or marken)
        self.k_speichern.setEnabled(aenderung)
        self.k_speichern.setToolTip("Das Original bleibt erhalten" if aenderung else "Noch ist nichts geändert")
        for teil in (self.k_zurueck, self.zeitfeld, self.seite, self.reiter, self.flaeche):
            teil.setEnabled(not speichert)

    def zuruecksetzen(self):
        self.streifen.anfang, self.streifen.ende = 0.0, self.streifen.dauer
        self.streifen.griff = None
        self.streifen.update()
        self.farbe.zuruecksetzen()
        self._laenge_zeigen()
        self._neu_zeichnen()

    def _arbeit_beginnt(self, wort):
        """Sperrt die Bedienung -> (abbruch, fortschritt) für den Arbeitsfaden"""
        self.marken.text_fertig()
        self.player.pause()
        self._suche_beenden()
        abbruch = self.abbruch = threading.Event()
        self.balken.setFormat(f"{wort} … %p %")
        self.balken.setValue(0)
        self._knoepfe()

        def fortschritt(anteil):
            jetzt = time.monotonic()
            if anteil >= 1 or jetzt - self.gemeldet > 0.1:
                self.gemeldet = jetzt
                self.bote.senden(lambda: self.balken.setValue(round(anteil * 100)))
        return abbruch, fortschritt

    def verfolgen(self):
        if self.abbruch or not self.marken.marken:
            return
        abbruch, fortschritt = self._arbeit_beginnt("Verfolgt")
        quelle, marken, alte = self.pfad, copy.deepcopy(self.marken.marken), self.marken.spuren

        def fertig(spuren, fehler):
            self.abbruch = None
            self._knoepfe()
            if fehler is None:
                self.marken.verfolgt(spuren, self.streifen.dauer)
                self.player.start()    # gleich zeigen, ob es passt
            elif not isinstance(fehler, Abgebrochen):
                Dialog(self, "Das Verfolgen hat nicht geklappt", str(fehler)).waehlen()
        self.bote.hintergrund(lambda: verfolgen(quelle, marken, fortschritt, abbruch, alte), fertig)

    def speichern(self):
        if self.abbruch or not self.k_speichern.isEnabled():
            return
        self.marken.text_fertig()
        quelle, marken = self.pfad, copy.deepcopy(self.marken.marken)
        if not self.video:
            _, fortschritt = self._arbeit_beginnt("Speichert")
            self.bote.hintergrund(lambda: self._foto_schreiben(quelle, marken), self._gespeichert)
            return
        werte, kennung = self._bearbeitung(), "bearbeitet" if self.geaendert else "markiert"
        spuren, erst_verfolgen = self.marken.spuren, self.marken.veraltet
        abbruch, fortschritt = self._arbeit_beginnt("Speichert")

        def arbeit():
            neu, start = spuren, 0.0
            if erst_verfolgen:
                start = 0.4
                neu = verfolgen(quelle, marken, lambda a: fortschritt(a * start), abbruch, spuren)
                neu.speichern(quelle)
            zeichner = mk.videozeichner(marken, neu) if marken else None
            ziel = ableger_datei(quelle, kennung, ".mp4")
            bearbeitung.video_bearbeiten(quelle, ziel, werte, lambda a: fortschritt(start + a * (1 - start)), abbruch,
                                         ueberlagerung=zeichner)
            return ziel
        self.bote.hintergrund(arbeit, self._gespeichert)

    @staticmethod
    def _foto_schreiben(quelle, marken):
        ziel = ableger_datei(quelle, "markiert")
        try:
            return mk.foto_exportieren(quelle, ziel, marken)
        except Exception:
            if os.path.getsize(ziel) == 0:
                os.unlink(ziel)
            raise

    def abbrechen(self):
        if self.abbruch:
            self.abbruch.set()

    def _gespeichert(self, ziel, fehler):
        self.abbruch = None
        self._knoepfe()
        if fehler is None:
            self.anhalten()
            self.gespeichert.emit(ziel)
        elif not isinstance(fehler, (Abgebrochen, bearbeitung.Abgebrochen)):
            Dialog(self, f"Das {'Video' if self.video else 'Foto'} wurde nicht gespeichert", f"{fehler}\n\nDas Original ist unverändert.").waehlen()

    def _gescheitert(self, _meldung):
        if self.pfad:
            self.flaeche.zeige(None, "Das Video lässt sich nicht öffnen. Die Datei ist vermutlich beschädigt.")


def rollfeld(innen, breite=288):
    """Seitenfeld, das bei kleinen Fenstern rollt."""
    rahmen = QScrollArea()
    rahmen.setWidgetResizable(True)
    rahmen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    rahmen.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    rahmen.setFixedWidth(breite)
    rahmen.setWidget(innen)
    return rahmen
