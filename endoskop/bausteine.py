"""Wiederverwendete Bedienelemente."""
import math
import threading

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import stil


class Bote(QObject):
    """Führt Arbeit in Threads aus und bringt die Ergebnisse in den Qt-Thread."""
    aufruf = Signal(object)

    def __init__(self):
        super().__init__()
        self.faeden = []
        self.aufruf.connect(self._ausfuehren, Qt.ConnectionType.QueuedConnection)

    def _ausfuehren(self, aktion):
        aktion()

    def senden(self, aktion):
        try:
            self.aufruf.emit(aktion)
        except RuntimeError:
            pass                       # Programm wird gerade beendet

    def hintergrund(self, arbeit, fertig=lambda ergebnis, fehler: None):
        """arbeit() im Thread, danach fertig(ergebnis, fehler) im Qt-Thread."""
        def lauf():
            ergebnis = fehler = None
            try:
                ergebnis = arbeit()
            except Exception as ausnahme:
                fehler = ausnahme
            self.senden(lambda: fertig(ergebnis, fehler))
        faden = threading.Thread(target=lauf, daemon=True)
        self.faeden = [f for f in self.faeden if f.is_alive()] + [faden]
        faden.start()
        return faden


def zu_qimage(bild):
    bild = bild.convert("RGB")
    return QImage(bild.tobytes(), bild.width, bild.height, bild.width * 3,
                  QImage.Format.Format_RGB888).copy()


def zeit_text(sekunden):
    sekunden = max(0, int(sekunden))
    stunden, rest = divmod(sekunden, 3600)
    text = f"{rest // 60:02d}:{rest % 60:02d}"
    return f"{stunden}:{text}" if stunden else text


def text(inhalt, art=None, umbruch=True):
    neu = QLabel(inhalt)
    neu.setWordWrap(umbruch)
    if art:
        neu.setProperty("art", art)
    return neu


def knopf(beschriftung, aktion, art=None, symbol=None, tipp=None, figur=None):
    # Qt setzt das Symbol sehr dicht an das Wort.
    neu = QPushButton("  " + beschriftung if (symbol or figur) and beschriftung else beschriftung)
    # Nur mit Tab fokussierbar: Ein Mausklick darf der Leertaste nicht das Foto wegnehmen.
    neu.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    neu.setAutoDefault(False)
    neu.clicked.connect(lambda: aktion())
    neu.setCursor(Qt.CursorShape.PointingHandCursor)
    if art:
        neu.setProperty("art", art)
    if symbol:
        neu.setIcon(stil.symbol(symbol, stil.TIEF if art == "haupt" else stil.KREIDE))
        neu.setIconSize(QSize(24, 24))
    if figur:
        neu.setIcon(stil.figur(figur, 38))
        neu.setIconSize(QSize(38, 38))
    if tipp:
        neu.setToolTip(tipp)
    neu.setAccessibleName(beschriftung or tipp or "")
    return neu


class RundKnopf(QAbstractButton):
    """Runder Knopf, auf Wunsch mit LED-Ring wie an der Spitze des Endoskops."""
    ANZAHL = 12

    def __init__(self, beschriftung, symbol, durchmesser, aktion, art="ruhig", ring=False, tipp=None,
                 gehaeuse=stil.TIEF):
        super().__init__()
        self.setText(beschriftung)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: aktion())
        self.setToolTip(tipp or "")
        self.symbol, self.art, self.ring, self.gehaeuse = symbol, art, ring, gehaeuse
        self.leds = "aus"              # aus | laeuft | an
        self._schritt = 0
        self._uhr = QTimer(self, interval=90)
        self._uhr.timeout.connect(self._weiter)
        self.setFixedSize(durchmesser, durchmesser)

    def setze(self, beschriftung=None, symbol=None, art=None, leds=None):
        if beschriftung is not None:
            self.setText(beschriftung)
        self.symbol, self.art = symbol or self.symbol, art or self.art
        if leds and leds != self.leds:
            self.leds = leds
            if leds == "laeuft":
                self._uhr.start()
            else:
                self._uhr.stop()
        self.update()

    def _weiter(self):
        self._schritt = (self._schritt + 1) % self.ANZAHL
        self.update()

    def _helligkeit(self, nummer):
        if self.leds == "laeuft":
            return max(0.0, 1 - ((self._schritt - nummer) % self.ANZAHL) / 5)
        return 1.0 if self.leds == "an" else 0.0

    def enterEvent(self, ereignis):
        self.update()
        super().enterEvent(ereignis)

    def leaveEvent(self, ereignis):
        self.update()
        super().leaveEvent(ereignis)

    def hitButton(self, punkt):
        mitte = self.rect().center()
        return math.hypot(punkt.x() - mitte.x(), punkt.y() - mitte.y()) <= self.width() / 2

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        breite = self.width()
        mitte = QPointF(breite / 2, breite / 2)
        radius = breite / 2 - 3
        maler.setPen(Qt.PenStyle.NoPen)
        if self.ring:
            maler.setBrush(QColor(self.gehaeuse))
            maler.drawEllipse(mitte, radius, radius)
            led = breite * 0.027
            bahn = radius - led * 2.3
            for nummer in range(self.ANZAHL):
                winkel = math.radians(nummer * 360 / self.ANZAHL - 90)
                punkt = QPointF(mitte.x() + bahn * math.cos(winkel), mitte.y() + bahn * math.sin(winkel))
                maler.setBrush(QColor(stil.HELL))
                maler.drawEllipse(punkt, led, led)
                hell = self._helligkeit(nummer)
                if hell:
                    farbe = QColor(stil.LICHT)
                    farbe.setAlphaF(0.22 * hell)
                    maler.setBrush(farbe)
                    maler.drawEllipse(punkt, led * 1.9, led * 1.9)
                    farbe.setAlphaF(hell)
                    maler.setBrush(farbe)
                    maler.drawEllipse(punkt, led, led)
            radius = bahn - led * 2.5
        flaeche, schrift = {"licht": (stil.LICHT, stil.TIEF), "rot": (stil.ROT, stil.KREIDE),
                            "ruhig": (stil.HELL, stil.KREIDE)}[self.art]
        if not self.isEnabled():
            flaeche = stil.TIEF if self.gehaeuse == stil.PETROL else stil.PETROL if self.ring else "#1F4F5B"
            schrift = "#6F9198"
            if self.leds == "laeuft":
                schrift = stil.KREIDE
        farbe = QColor(flaeche)
        if self.isDown():
            farbe = farbe.darker(115)
        elif self.isEnabled() and self.underMouse():
            farbe = farbe.lighter(112)
        maler.setBrush(farbe)
        maler.drawEllipse(mitte, radius, radius)
        if self.hasFocus():
            maler.setBrush(Qt.BrushStyle.NoBrush)
            maler.setPen(QPen(QColor(stil.KREIDE), 3))
            maler.drawEllipse(mitte, radius - 3, radius - 3)
        groesse = radius * 0.84
        hoehe = max(15, round(radius * 0.29))
        oben = mitte.y() - (groesse + hoehe * 1.2) / 2 - radius * 0.03
        stil.male_figur(maler, self.symbol, QRectF(mitte.x() - groesse / 2, oben, groesse, groesse), schrift,
                        self.isEnabled() or self.leds == "laeuft")
        maler.setPen(QColor(schrift))
        maler.setFont(stil.schrift(hoehe, True))
        maler.drawText(QRectF(0, oben + groesse, breite, hoehe * 1.35),
                       Qt.AlignmentFlag.AlignCenter, self.text())


class Bildflaeche(QWidget):
    """Zeigt ein Bild eingepasst auf Schwarz, dazu die Aufnahmezeit."""
    geklickt = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.bild = None
        self.text = self.aufnahme_text = ""

    def zeige(self, bild=None, text=""):
        self.bild, self.text = bild, text
        self.update()

    def setze(self, **werte):
        if any(getattr(self, name) != wert for name, wert in werte.items()):
            self.__dict__.update(werte)
            self.update()

    def mousePressEvent(self, ereignis):
        if ereignis.button() == Qt.MouseButton.LeftButton:
            self.geklickt.emit()

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.fillRect(self.rect(), QColor("black"))
        if self.bild is not None and not self.bild.isNull():
            groesse = QSize(self.bild.size()).scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            maler.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            maler.drawImage(QRectF((self.width() - groesse.width()) / 2,
                                   (self.height() - groesse.height()) / 2,
                                   groesse.width(), groesse.height()), self.bild)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.text:
            maler.fillRect(self.rect(), QColor(0, 0, 0, 170))
            maler.setFont(stil.schrift(24))
            maler.setPen(QColor(stil.KREIDE))
            rand = max(40, (self.width() - 640) // 2)
            maler.drawText(self.rect().adjusted(rand, 60, -rand, -60),
                           Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)
        if self.aufnahme_text:
            maler.setFont(stil.schrift(22, True))
            breite = maler.fontMetrics().horizontalAdvance(self.aufnahme_text) + 52
            oben = self.height() - 56
            grund = QColor(stil.TIEF)
            grund.setAlpha(215)
            maler.setPen(Qt.PenStyle.NoPen)
            maler.setBrush(grund)
            maler.drawRoundedRect(QRectF(16, oben, breite, 40), 9, 9)
            maler.setBrush(QColor(stil.ROT))
            maler.drawEllipse(QPointF(37, oben + 20), 7, 7)
            maler.setPen(QColor(stil.KREIDE))
            maler.drawText(QRectF(54, oben, breite, 40), Qt.AlignmentFlag.AlignVCenter, self.aufnahme_text)


class Statusschild(QWidget):
    """Status und WLAN-Stärke. Liegt als eigenes Element über dem Bild, nie in den Bilddaten."""

    def __init__(self, flaeche):
        super().__init__(flaeche)
        self.text = self.warnung = self.signal_text = ""
        self.stufe = 0
        self.move(16, 16)
        self.hide()

    def setze(self, text, warnung="", stufe=0, signal_text=""):
        neu = (text, warnung, stufe, signal_text)
        if neu == (self.text, self.warnung, self.stufe, self.signal_text):
            return
        self.text, self.warnung, self.stufe, self.signal_text = neu
        self.setToolTip(signal_text)
        self.setAccessibleName(", ".join(teil for teil in (text, warnung, signal_text) if teil))
        self.anpassen()

    def anpassen(self):
        breite = 14
        for teil in self._teile():
            breite += teil[1] + 14
        self.resize(min(breite, self.parent().width() - 32), 38)
        self.setVisible(breite > 14)
        self.update()

    def _teile(self):
        teile = []
        if self.stufe:
            teile.append(("signal", 27))
        for inhalt, fett in ((self.text, False), (self.warnung, True)):
            if inhalt:
                teile.append((inhalt, QFontMetrics(stil.schrift(16, fett)).horizontalAdvance(inhalt) + 1))
        return teile

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        grund = QColor(stil.TIEF)
        grund.setAlpha(225)
        maler.setPen(Qt.PenStyle.NoPen)
        maler.setBrush(grund)
        maler.drawRoundedRect(self.rect(), 9, 9)
        x = 14
        for inhalt, breite in self._teile():
            if inhalt == "signal":
                for balken in range(4):
                    hoehe = 7 + balken * 4
                    maler.setPen(Qt.PenStyle.NoPen)
                    maler.setBrush(QColor(stil.KREIDE if balken < self.stufe else stil.HELL))
                    maler.drawRoundedRect(QRectF(x + balken * 7, 28.5 - hoehe, 5, hoehe), 1.5, 1.5)
            else:
                maler.setFont(stil.schrift(16, inhalt == self.warnung))
                maler.setPen(QColor(stil.KREIDE))
                platz = self.width() - x - 14
                maler.drawText(QRectF(x, 0, platz, 38), Qt.AlignmentFlag.AlignVCenter,
                               maler.fontMetrics().elidedText(inhalt, Qt.TextElideMode.ElideRight, platz))
            x += breite + 14


class Logo(QWidget):
    def __init__(self, breite, deckkraft):
        super().__init__()
        self.deckkraft = deckkraft
        self.setFixedSize(breite, round(breite / stil.logo_verhaeltnis()))
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAccessibleName("Schriimo")

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setOpacity(self.deckkraft)
        stil.male_logo(maler, self.rect())


class Symbolbild(QWidget):
    def __init__(self, name, groesse=24, farbe=stil.KREIDE):
        super().__init__()
        self.name, self.farbe = name, farbe
        self.setFixedSize(groesse, groesse)

    def setze(self, name):
        self.name = name
        self.update()

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        stil.male_symbol(maler, self.name, self.farbe, self.rect())


class Figur(QWidget):
    def __init__(self, name, groesse):
        super().__init__()
        self.name = name
        self.setFixedSize(groesse, groesse)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

    def setze(self, name):
        self.name = name
        self.update()

    def paintEvent(self, _ereignis):
        maler = QPainter(self)
        maler.setRenderHint(QPainter.RenderHint.Antialiasing)
        stil.male_figur(maler, self.name, self.rect())


class Dialog(QDialog):
    """Frage oder Meldung; waehlen() liefert die Nummer des Knopfs, -1 bei Abbruch.

    knoepfe: [(Beschriftung, Art)]; der erste ist die Vorgabe für Enter."""

    def __init__(self, eltern, titel, inhalt, knoepfe=(("Verstanden", "haupt"),), haken=None,
                 figur=None):
        super().__init__(eltern)
        self.setWindowTitle(titel)
        self.setFixedWidth(540)
        self.wahl = -1
        self.aufbau = QVBoxLayout(self)
        self.aufbau.setContentsMargins(28, 24, 28, 24)
        self.aufbau.setSpacing(14)
        if figur and stil.figur_da(figur):
            self.aufbau.addWidget(Figur(figur, 110), 0, Qt.AlignmentFlag.AlignHCenter)
        self.aufbau.addWidget(text(titel, "untertitel"))
        if inhalt:
            koerper = text(inhalt, "lauftext")
            koerper.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            koerper.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.aufbau.addWidget(koerper)
        self.mitte = QVBoxLayout()
        self.aufbau.addLayout(self.mitte)
        self.haken = QCheckBox(haken) if haken else None
        if self.haken:
            self.aufbau.addWidget(self.haken)
        self.aufbau.addSpacing(6)
        # Viele Knöpfe passen nicht nebeneinander, dann stehen sie untereinander.
        reihe = QHBoxLayout() if len(knoepfe) <= 2 else QVBoxLayout()
        reihe.setSpacing(10)
        self.knoepfe = []
        for nummer, (beschriftung, art) in enumerate(knoepfe):
            neu = knopf(beschriftung, lambda n=nummer: self._gewaehlt(n), art)
            neu.setAutoDefault(True)
            self.knoepfe.append(neu)
        for neu in reversed(self.knoepfe) if len(knoepfe) <= 2 else self.knoepfe:
            reihe.addWidget(neu)
        self.knoepfe[0].setDefault(True)
        self.aufbau.addLayout(reihe)

    def _gewaehlt(self, nummer):
        self.wahl = nummer
        self.accept()

    def showEvent(self, ereignis):
        # Umbrochene Texte: Qt schätzt die Höhe sonst zu groß.
        self.setFixedHeight(self.aufbau.totalHeightForWidth(self.width()))
        super().showEvent(ereignis)

    def waehlen(self):
        self.exec()
        return self.wahl
