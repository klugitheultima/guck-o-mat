"""Markieren: Zeichnen und Verschieben im Bild, daneben das Seitenfeld mit Farben und Liste."""
import copy
import math

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QGridLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import markierungen as mk
from . import stil
from .bausteine import Bildflaeche, knopf, text

HINWEISE = {
    None: "Wähle Kreis, Frei oder Punkt und zeichne ins Bild.",
    "kreis": "Drück in die Mitte und zieh den Kreis auf.",
    "frei": "Fahre mit gedrückter Maustaste einmal um die Stelle herum.",
    "punkt": "Klick auf die Stelle.",
}
ENG = " Möglichst eng einkreisen, dann bleibt die Markierung besser dran."
NICHT_VERFOLGT = ("{} nicht verfolgen. Setz einen Punkt auf eine auffällige Stelle oder kreise enger ein.")


def punkte_an(m, lage, groesse):
    """Die Punkte einer Markierung an der Stelle, an der sie gerade zu sehen ist (0..1)."""
    if lage is None:
        return list(m.punkte)
    mass = np.array(groesse, float)
    p = np.asarray(m.punkte, float) * mass
    w = math.radians(lage.drehung)
    c, s = math.cos(w) * lage.skala, math.sin(w) * lage.skala
    mitte = np.array(mk.mitte(m.art, m.punkte)) * mass
    p = (p - mitte) @ np.array([[c, s], [-s, c]]) + np.array([lage.x, lage.y]) * mass
    return [tuple(map(float, q)) for q in p / mass]


class Zeichenflaeche(Bildflaeche):
    """Bild mit Markierungen darüber. Gezeichnet wird in Fenstergröße, nie in die Bilddaten."""

    def __init__(self):
        super().__init__()
        self.feld = None               # Markierfeld, wenn gerade markiert werden darf
        self.zeigen = lambda: []       # -> [(Markierung, Lage oder None)]
        self.auswahl = lambda: None
        self.entwurf = None            # Markierung, die gerade gezeichnet wird
        self.setMouseTracking(True)

    def groesse(self):
        r = self.bildrechteck()
        return r.width(), r.height()

    def umriss(self, m, lage):
        r = self.bildrechteck()
        return mk.umriss(m, self.groesse(), lage) + (r.x(), r.y())

    def treffer(self, stelle):
        """Kleinste Markierung unter der Maus -> (Markierung, Lage) oder None"""
        gefunden = []
        for m, lage in self.zeigen():
            form = self.umriss(m, lage).astype(np.float32)
            if m.art == "punkt":
                if math.dist(form[0], (stelle.x(), stelle.y())) < 20:
                    gefunden.append((0, m, lage))
            elif cv2.pointPolygonTest(form, (stelle.x(), stelle.y()), True) > -10:
                gefunden.append((cv2.contourArea(form), m, lage))
        return min(gefunden, key=lambda g: g[0])[1:] if gefunden else None

    def mousePressEvent(self, ereignis):
        if self.feld is None:
            super().mousePressEvent(ereignis)
        elif ereignis.button() == Qt.MouseButton.LeftButton and not self.bildrechteck().isEmpty():
            self.feld.maus_druck(ereignis.position())

    def mouseMoveEvent(self, ereignis):
        if self.feld is None:
            super().mouseMoveEvent(ereignis)
        elif not self.bildrechteck().isEmpty():
            self.feld.maus_zug(ereignis.position(), bool(ereignis.buttons() & Qt.MouseButton.LeftButton))

    def mouseReleaseEvent(self, ereignis):
        if self.feld is None:
            super().mouseReleaseEvent(ereignis)
        else:
            self.feld.maus_los()

    def mouseDoubleClickEvent(self, ereignis):
        if self.feld is not None and self.treffer(ereignis.position()):
            self.feld.umbenennen()

    def resizeEvent(self, ereignis):
        super().resizeEvent(ereignis)
        if self.feld is not None and self.feld.schreibt and self.feld.gewaehlt:
            self.feld.eingabe_platzieren()

    def paintEvent(self, ereignis):
        super().paintEvent(ereignis)
        if self.bildrechteck().isEmpty() or self.text:
            return
        maler = QPainter(self)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        maler.setClipRect(self.bildrechteck())
        liste = self.zeigen() + ([(self.entwurf, None)] if self.entwurf else [])
        for m, lage in liste:
            maler.setOpacity(lage.deckkraft if lage else 1)
            self._male(maler, m, self.umriss(m, lage), m is self.auswahl())

    def _male(self, maler, m, form, gewaehlt):
        farbe = QColor(mk.FARBEN[m.farbe % len(mk.FARBEN)][1])
        saum = QColor(stil.TIEF if farbe.lightness() > 95 else stil.KREIDE)
        maler.setBrush(Qt.BrushStyle.NoBrush)
        dick = 4.5 if gewaehlt else 3
        if m.art == "punkt":
            mitte = QPointF(*form[0])
            for stift, breite in ((saum, dick + 3), (farbe, dick)):
                maler.setPen(QPen(stift, breite))
                maler.drawEllipse(mitte, 9, 9)
        else:
            vieleck = QPolygonF([QPointF(*p) for p in form])
            for stift, breite in ((saum, dick + 3), (farbe, dick)):
                maler.setPen(QPen(stift, breite, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                  Qt.PenJoinStyle.RoundJoin))
                maler.drawPolygon(vieleck)
        if gewaehlt and m.art == "kreis":
            maler.setPen(QPen(saum, 2))
            maler.setBrush(QColor(stil.KREIDE))
            maler.drawEllipse(QPointF(*form[0]), 8, 8)
        if m.text and not (gewaehlt and self.feld is not None and self.feld.schreibt):
            maler.setFont(stil.schrift(16, True))
            inhalt = maler.fontMetrics().elidedText(m.text, Qt.TextElideMode.ElideRight, 260)
            schild = self.neben(form, maler.fontMetrics().horizontalAdvance(inhalt) + 30, 30)
            maler.setPen(Qt.PenStyle.NoPen)
            maler.setBrush(QColor(stil.TIEF))
            maler.drawRoundedRect(schild, 6, 6)
            maler.setBrush(farbe)
            maler.drawRoundedRect(QRectF(schild.x(), schild.y(), 9, schild.height()), 4, 4)
            maler.setPen(QColor(stil.KREIDE))
            maler.drawText(schild.adjusted(18, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, inhalt)

    def neben(self, form, breite, hoehe):
        """Freie Stelle rechts, links oder unter der Form, immer ganz im Bild."""
        r = self.bildrechteck()
        (x0, y0), (x1, y1) = form.min(0), form.max(0)
        y = (y0 + y1 - hoehe) / 2
        if x1 + 16 + breite <= r.right():
            x = x1 + 16
        elif x0 - 16 - breite >= r.x():
            x = x0 - 16 - breite
        else:
            x, y = (x0 + x1 - breite) / 2, y1 + 16 if y1 + 16 + hoehe <= r.bottom() else y0 - 16 - hoehe
        return QRectF(max(r.x(), min(r.right() - breite, x)), max(r.y(), min(r.bottom() - hoehe, y)), breite, hoehe)


class Farbpunkt(QAbstractButton):
    def __init__(self, nummer):
        super().__init__()
        name, self.farbe = mk.FARBEN[nummer]
        self.setCheckable(True)
        self.setFixedSize(44, 40)
        self.setToolTip(name)
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        maler.setOpacity(1 if self.isEnabled() else 0.35)
        mitte = QPointF(self.width() / 2, self.height() / 2)
        if self.isChecked() or self.hasFocus():
            maler.setPen(QPen(QColor(stil.KREIDE), 3))
            maler.setBrush(Qt.BrushStyle.NoBrush)
            maler.drawEllipse(mitte, 17, 17)
        maler.setPen(QPen(QColor(stil.TIEF), 1))
        maler.setBrush(QColor(self.farbe))
        maler.drawEllipse(mitte, 12, 12)


class Markierfeld(QWidget):
    """Seitenfeld. Jede Änderung wird sofort neben der Aufnahme gespeichert."""
    geaendert = Signal()
    zeichnen_beginnt = Signal()
    verfolgen = Signal()
    zeige_zeit = Signal(float)

    def __init__(self, flaeche):
        super().__init__()
        self.setObjectName("feld")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.flaeche = flaeche
        flaeche.zeigen, flaeche.auswahl = self.sichtbare, lambda: self.gewaehlt
        self.eingabe = QLineEdit(flaeche)
        self.eingabe.setPlaceholderText("Was ist hier zu sehen?")
        self.eingabe.setMaxLength(80)
        self.eingabe.setFixedWidth(250)
        self.eingabe.editingFinished.connect(self.text_fertig)
        self.eingabe.hide()

        aufbau = QVBoxLayout(self)
        aufbau.setContentsMargins(12, 12, 12, 12)
        aufbau.setSpacing(6)
        reihe = QGridLayout()
        reihe.setSpacing(6)
        self.werkzeuge = {}
        for spalte, (art, wort) in enumerate((("kreis", "Kreis"), ("frei", "Frei"), ("punkt", "Punkt"))):
            neu = knopf(wort, lambda a=art: self.waehle_werkzeug(a), "werkzeug", art)
            neu.setText(wort)
            neu.setCheckable(True)
            self.werkzeuge[art] = neu
            reihe.addWidget(neu, 0, spalte)
        aufbau.addLayout(reihe)
        self.hinweis = text("", "matt")
        aufbau.addWidget(self.hinweis)
        farben = QGridLayout()
        farben.setSpacing(2)
        gruppe = QButtonGroup(self)
        self.farben = []
        for nummer in range(len(mk.FARBEN)):
            punkt = Farbpunkt(nummer)
            punkt.clicked.connect(lambda _=False, n=nummer: self.faerben(n))
            gruppe.addButton(punkt)
            farben.addWidget(punkt, nummer // 5, nummer % 5)
            self.farben.append(punkt)
        self.farben[0].setChecked(True)
        aufbau.addLayout(farben)
        self.liste = QListWidget()
        self.liste.setObjectName("marken")
        self.liste.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.liste.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)      # gibt als Erste nach
        self.liste.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.liste.itemClicked.connect(lambda e: self.waehle(self.marken[self.liste.row(e)], springen=True))
        self.liste.itemDoubleClicked.connect(lambda _: self.umbenennen())
        aufbau.addWidget(self.liste, 1)
        tat = QGridLayout()
        tat.setSpacing(6)
        self.k_name = knopf("Umbenennen", self.umbenennen, "umriss")
        self.k_weg = knopf("Löschen", self.loeschen, "umriss", tipp="Markierung löschen (Entf)")
        self.k_undo = knopf("Rückgängig", self.rueckgaengig, "umriss", tipp="Strg+Z")
        tat.addWidget(self.k_name, 0, 0)
        tat.addWidget(self.k_weg, 0, 1)
        tat.addWidget(self.k_undo, 1, 0, 1, 2)
        aufbau.addLayout(tat)
        self.k_verfolgen = knopf("Verfolgen", self.verfolgen.emit, "haupt", None,
                                 "Die Markierungen wandern im ganzen Video mit")
        aufbau.addWidget(self.k_verfolgen)
        self.oeffne(None, False)

    def oeffne(self, pfad, video):
        """Lädt die Markierungen einer Aufnahme; None schließt sie."""
        self.eingabe.hide()
        self.pfad, self.video = pfad, video
        self.marken, self.verlauf = [], []
        self.gewaehlt = self.werkzeug = self.zug = self.flaeche.entwurf = None
        self.spuren, self.zeit, self.meldung = None, 0.0, ""
        self.k_verfolgen.setVisible(video)
        if pfad:
            try:
                self.marken = mk.laden(pfad)
            except mk.MarkierungsFehler as fehler:
                self.meldung = str(fehler)
        self._auffrischen()

    # --- Was gerade zu sehen ist ---

    def lagen(self):
        if self.spuren is None:
            from .verfolgung import Spuren
            self.spuren = Spuren([0.0], 0.001)      # noch nicht verfolgt: nur dort, wo gezeichnet wurde
        return self.spuren.lagen(self.zeit, self.marken)

    def sichtbare(self):
        if not self.video:
            return [(m, None) for m in self.marken]
        lagen = self.lagen()
        return [(m, lagen[m.id]) for m in self.marken if m.id in lagen and lagen[m.id].sichtbar]

    @property
    def veraltet(self):
        """Neu oder verschoben, muss erst (wieder) verfolgt werden."""
        return self.video and any(self.spuren is None or not self.spuren.aktuell(m) for m in self.marken)

    def setze_zeit(self, zeit):
        self.zeit = zeit
        self.flaeche.update()

    # --- Ändern ---

    def _merken(self):
        self.verlauf = self.verlauf[-49:] + [copy.deepcopy(self.marken)]

    def _gesichert(self):
        self.meldung = ""
        try:
            mk.speichern(self.pfad, self.marken)
        except mk.MarkierungsFehler as fehler:
            self.meldung = str(fehler)
        self._auffrischen()

    def _auffrischen(self):
        self.liste.clear()
        for m in self.marken:
            eintrag = QListWidgetItem(stil.farbsymbol(mk.FARBEN[m.farbe][1]), m.text or "ohne Text")
            self.liste.addItem(eintrag)
            if m is self.gewaehlt:
                self.liste.setCurrentItem(eintrag)
        voll = len(self.marken) >= mk.MAX_MARKIERUNGEN
        for art, werkzeug in self.werkzeuge.items():
            werkzeug.setEnabled(not voll)
            werkzeug.setChecked(art == self.werkzeug)
        for teil in (self.k_name, self.k_weg):
            teil.setEnabled(self.gewaehlt is not None)
        self.k_undo.setEnabled(bool(self.verlauf))
        self.k_verfolgen.setEnabled(bool(self.veraltet))
        if self.gewaehlt:
            self.farben[self.gewaehlt.farbe].setChecked(True)
        if self.meldung:
            hinweis = self.meldung
        elif self.werkzeug:
            hinweis = HINWEISE[self.werkzeug] + (ENG if self.video and self.werkzeug != "punkt" else "")
        elif self.veraltet:
            hinweis = "Drück auf Verfolgen, dann wandern die Markierungen im Video mit."
        elif voll:
            hinweis = f"Mehr als {mk.MAX_MARKIERUNGEN} Markierungen gehen nicht."
        elif self.marken and self.video:
            hinweis = "Sitzt etwas falsch? Halte das Video dort an und zieh die Markierung zurecht."
        else:
            hinweis = HINWEISE[None]
        self.hinweis.setText(hinweis)
        self.flaeche.update()
        self.geaendert.emit()

    def waehle_werkzeug(self, art):
        self.text_fertig()
        self.werkzeug = None if self.werkzeug == art else art
        self.gewaehlt, self.meldung = None, ""
        if self.werkzeug:
            self.zeichnen_beginnt.emit()
            benutzt = {m.farbe for m in self.marken}      # jede neue Markierung bekommt eine eigene Farbe
            frei = [n for n in range(len(mk.FARBEN)) if n not in benutzt]
            self.farben[frei[0] if frei else 0].setChecked(True)
        self._auffrischen()

    def _farbe(self):
        return next(n for n, punkt in enumerate(self.farben) if punkt.isChecked())

    def waehle(self, m, springen=False):
        self.gewaehlt = m
        self._auffrischen()
        if m and springen and self.video and all(m is not s for s, _ in self.sichtbare()):
            self.zeige_zeit.emit(m.zeit)

    def faerben(self, nummer):
        if self.gewaehlt and self.gewaehlt.farbe != nummer:
            self._merken()
            self.gewaehlt.farbe = nummer
            self._gesichert()

    def loeschen(self):
        if self.gewaehlt:
            self.eingabe.hide()
            self._merken()
            self.marken = [m for m in self.marken if m is not self.gewaehlt]
            self.gewaehlt = None
            self._gesichert()

    def rueckgaengig(self):
        if self.verlauf:
            self.eingabe.hide()
            self.marken, self.gewaehlt = self.verlauf.pop(), None
            self._gesichert()

    def umbenennen(self):
        if self.gewaehlt is None:
            return
        sichtbar = [lage for m, lage in self.sichtbare() if m is self.gewaehlt]
        lage = sichtbar[0] if sichtbar else None
        if not sichtbar:
            self.zeige_zeit.emit(self.gewaehlt.zeit)      # dorthin, wo sie gezeichnet wurde
        self.eingabe_ort = lage
        self.eingabe_platzieren()
        self.eingabe.setText(self.gewaehlt.text)
        self.eingabe.show()
        self.eingabe.raise_()
        self.eingabe.setFocus()
        self.eingabe.selectAll()

    def eingabe_platzieren(self):
        platz = self.flaeche.neben(self.flaeche.umriss(self.gewaehlt, self.eingabe_ort), 250, 48)
        self.eingabe.move(platz.topLeft().toPoint())

    @property
    def schreibt(self):
        return not self.eingabe.isHidden()

    def text_fertig(self):
        if not self.schreibt:
            return
        self.eingabe.hide()
        neu = self.eingabe.text().strip()
        self.window().setFocus()
        if self.gewaehlt and neu != self.gewaehlt.text:
            self._merken()
            self.gewaehlt.text = neu
            self._gesichert()

    # --- Maus im Bild ---

    def _punkt(self, stelle):
        return tuple(min(1.0, max(0.0, p)) for p in self.flaeche.bildpunkt(stelle))

    def maus_druck(self, stelle):
        self.text_fertig()
        punkt = self._punkt(stelle)
        if self.werkzeug:
            self.zeichnen_beginnt.emit()
            self.zug = ("neu", [punkt])
            self._entwerfen()
            return
        treffer = self.flaeche.treffer(stelle)
        self.waehle(treffer[0] if treffer else None)
        if treffer:
            self.zeichnen_beginnt.emit()
            m, lage = treffer
            punkte = punkte_an(m, lage, self.flaeche.groesse())
            griff = self.flaeche.umriss(m, lage)[0]
            am_rand = m.art == "kreis" and math.dist(griff, (stelle.x(), stelle.y())) < 16
            self.zug = ("rand" if am_rand else "schieben", punkte, stelle, copy.deepcopy(self.marken))

    def _entwerfen(self):
        punkte = self.zug[1]
        fertig = {"kreis": len(punkte) > 1, "frei": len(punkte) > 2, "punkt": True}[self.werkzeug]
        self.flaeche.entwurf = mk.Markierung.neu(self.werkzeug, punkte, "", self._farbe(), self.zeit) if fertig else None
        self.flaeche.update()

    def maus_zug(self, stelle, gedrueckt):
        if not gedrueckt or self.zug is None:
            if self.werkzeug:
                form = Qt.CursorShape.CrossCursor
            else:
                form = Qt.CursorShape.SizeAllCursor if self.flaeche.treffer(stelle) else Qt.CursorShape.ArrowCursor
            self.flaeche.setCursor(form)
            return
        punkt = self._punkt(stelle)
        if self.zug[0] == "neu":
            if self.werkzeug == "frei":
                if math.dist(punkt, self.zug[1][-1]) > 0.006:
                    self.zug[1].append(punkt)
            elif self.werkzeug == "kreis":
                self.zug = ("neu", [self.zug[1][0], punkt])
            else:
                self.zug = ("neu", [punkt])
            self._entwerfen()
            return
        art, punkte, start, vorher = self.zug
        weg = stelle - start
        if vorher is not None:
            if weg.manhattanLength() < 5:
                return                 # ein Klick ist noch kein Verschieben
            self.verlauf = self.verlauf[-49:] + [vorher]
            self.zug = (art, punkte, start, None)
        breite, hoehe = self.flaeche.groesse()
        dx, dy = weg.x() / breite, weg.y() / hoehe
        # Die Mitte bleibt im Bild, sonst ist die Markierung nicht mehr zu greifen.
        x, y = mk.mitte(self.gewaehlt.art, punkte)
        dx, dy = min(1 - x, max(-x, dx)), min(1 - y, max(-y, dy))
        neu = [punkte[0], punkt] if art == "rand" else [(px + dx, py + dy) for px, py in punkte]
        if self.video:
            self.gewaehlt.korrigieren(self.zeit, neu)
        else:
            self.gewaehlt.punkte = neu
        self.flaeche.update()

    def maus_los(self):
        zug, self.zug = self.zug, None
        if zug is None:
            return
        if zug[0] != "neu":
            if zug[3] is None:
                self._gesichert()
            return
        m, self.flaeche.entwurf = self.flaeche.entwurf, None
        if m is not None and m.art != "punkt":
            form = self.flaeche.umriss(m, None)
            if np.ptp(form, axis=0).max() < 12:
                m = None               # nur geklickt statt gezogen
        if m is None:
            self.flaeche.update()
            return
        self._merken()
        self.marken.append(m)
        self.gewaehlt, self.werkzeug = m, None
        self._gesichert()
        self.umbenennen()

    # --- Verfolgen ---

    def verfolgt(self, spuren, dauer):
        """Neue Spuren übernehmen und in einfachen Worten sagen, was nicht geklappt hat."""
        self.spuren = spuren
        try:
            spuren.speichern(self.pfad)
        except (mk.MarkierungsFehler, OSError) as fehler:
            print(f"Spuren speichern: {fehler}")     # lassen sich jederzeit neu berechnen
        schlecht = [f"„{m.text}“" if m.text else "Eine Markierung" for m in self.marken
                    if spuren.sichtbarer_anteil(m.id) * dauer < min(1.0, dauer * 0.2)]
        self.meldung = NICHT_VERFOLGT.format(
            ", ".join(schlecht) + (" ließ sich" if len(schlecht) == 1 else " ließen sich")) if schlecht else ""
        self._auffrischen()

    def zeitbereiche(self):
        """-> (Farbe, [(von, bis)]) der gewählten Markierung für die Zeitleiste"""
        if not self.video or self.gewaehlt is None or self.spuren is None or not self.spuren.aktuell(self.gewaehlt):
            return None
        return mk.FARBEN[self.gewaehlt.farbe][1], self.spuren.bereiche_sichtbar(self.gewaehlt.id)
