"""Anleitung vor dem Verbinden."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import stil
from .bausteine import Figur, Marke, RundKnopf, Symbolbild, text

SCHRITTE = (
    ("Endoskop einschalten", "Die WLAN-Anzeige am Griff leuchtet."),
    ("Verbinden drücken", "Das Programm wechselt in das WLAN des Endoskops."),
    ("Arbeiten", "Mit Trennen kommt dein vorheriges WLAN zurück."),
)
INTERNET = {
    True: ("kabel", "Das Internet läuft über dein Netzwerkkabel weiter."),
    False: ("wlan", "Solange das Endoskop verbunden ist, hat dieser Computer kein Internet. "
                    "Tipp: Mit einem Netzwerkkabel (LAN) läuft es weiter."),
    None: ("info", "Solange das Endoskop verbunden ist, hast du über WLAN kein Internet. "
                   "Mit einem Netzwerkkabel (LAN) läuft es weiter."),
}


class Startseite(QWidget):
    def __init__(self, verbinden):
        super().__init__()
        self.k_verbinden = RundKnopf("Verbinden", "verbinden", 236, verbinden, "haupt", ring=True,
                                     gehaeuse=stil.FLAECHE)
        self.status = text("", "lauftext")
        self.status.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.status.setFixedSize(270, 76)

        links = QVBoxLayout()
        links.setSpacing(0)
        gitter = QGridLayout()
        gitter.setHorizontalSpacing(20)
        gitter.setVerticalSpacing(24)
        gitter.setColumnStretch(1, 1)
        for nummer, (titel, satz) in enumerate(SCHRITTE, 1):
            zahl = QLabel(str(nummer))
            zahl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            zahl.setFixedSize(46, 46)
            zahl.setStyleSheet(f"border: 2px solid {stil.LINIE}; border-radius: 23px; "
                               "font-size: 21px; font-weight: 600;")
            gitter.addWidget(zahl, nummer, 0, Qt.AlignmentFlag.AlignTop)
            block = QVBoxLayout()
            block.setSpacing(3)
            block.addWidget(text(titel, "untertitel"))
            satz = text(satz, "matt")
            satz.setFont(stil.schrift(17))
            block.addWidget(satz)
            block.addStretch(1)
            gitter.addLayout(block, nummer, 1)
        links.addLayout(gitter)

        rechts = QVBoxLayout()
        rechts.setSpacing(16)
        rechts.addStretch(1)
        rechts.addWidget(self.k_verbinden, 0, Qt.AlignmentFlag.AlignHCenter)
        rechts.addWidget(self.status, 0, Qt.AlignmentFlag.AlignHCenter)
        rechts.addStretch(1)

        oben = QHBoxLayout()
        oben.setSpacing(44)
        oben.addLayout(links, 1)
        oben.addLayout(rechts)

        karte = QFrame()
        karte.setObjectName("karte")
        zeile = QHBoxLayout(karte)
        zeile.setContentsMargins(20, 16, 20, 16)
        zeile.setSpacing(16)
        self.symbol = Symbolbild("info", 28)
        self.offline = Figur("wlan-weg", 56)
        zeile.addWidget(self.offline)
        self.internet = text("", "lauftext")
        zeile.addWidget(self.symbol)
        zeile.addWidget(self.internet, 1)

        block = QWidget()
        block.setMaximumWidth(880)
        innen = QVBoxLayout(block)
        innen.setContentsMargins(36, 24, 36, 24)
        innen.setSpacing(28)
        innen.addStretch(1)
        innen.addWidget(Marke(560), 0, Qt.AlignmentFlag.AlignLeft)
        innen.addLayout(oben)
        innen.addWidget(karte)
        innen.addStretch(1)
        aufbau = QHBoxLayout(self)
        aufbau.setContentsMargins(0, 0, 0, 0)
        aufbau.addStretch(1)
        aufbau.addWidget(block, 100)
        aufbau.addStretch(1)
        self.zeige_internet(None)

    def zeige_internet(self, ueber_kabel):
        symbol, satz = INTERNET[ueber_kabel]
        offline = ueber_kabel is False and stil.figur_da("wlan-weg")
        self.offline.setVisible(offline)
        self.symbol.setVisible(not offline)
        self.symbol.setze(symbol)
        self.internet.setText(satz)
