"""Bericht über unbekannte Kameras zum Kopieren, für `--diagnose` und die Hilfe."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from . import NAME
from .bausteine import Bote, knopf, text
from .diagnose import bericht
from .stil import programm


class DiagnoseFenster(QDialog):
    beendet = Signal()

    def __init__(self, ip=None, interface=None, eltern=None):
        super().__init__(eltern)
        self.setWindowTitle(f"{NAME}, Diagnose")
        self.resize(780, 560)
        self.hinweis = text("Prüfe das Endoskop, das dauert bis zu 30 Sekunden …", "lauftext")
        self.bericht = QPlainTextEdit(readOnly=True)
        self.kopieren = knopf("Bericht kopieren", self._kopieren, "haupt")
        self.kopieren.setEnabled(False)
        aufbau = QVBoxLayout(self)
        aufbau.setContentsMargins(28, 24, 28, 24)
        aufbau.setSpacing(14)
        aufbau.addWidget(text("Diagnose", "titel"))
        aufbau.addWidget(self.hinweis)
        aufbau.addWidget(self.bericht, 1)
        reihe = QHBoxLayout()
        reihe.addWidget(knopf("Schließen", self.close))
        reihe.addStretch(1)
        reihe.addWidget(self.kopieren)
        aufbau.addLayout(reihe)
        self.bote = Bote()
        self.faden = self.bote.hintergrund(lambda: bericht(ip, interface), self._zeigen)
        self.finished.connect(lambda _: self.beendet.emit())

    def _zeigen(self, ergebnis, fehler):
        if fehler:
            self.hinweis.setText("Die Diagnose hat nicht geklappt. Kopiere die Meldung trotzdem, sie hilft weiter.")
            self.bericht.setPlainText(f"{type(fehler).__name__}: {fehler}")
        else:
            self.hinweis.setText("Fertig. Lies den Bericht kurz durch und stelle ihn mit Hersteller und Modell "
                                 "auf GitHub als Issue ein.")
            self.bericht.setPlainText(ergebnis)
        self.kopieren.setEnabled(True)

    def _kopieren(self):
        QGuiApplication.clipboard().setText(self.bericht.toPlainText())
        self.kopieren.setText("Kopiert")


def diagnose_zeigen(ip=None):
    app = programm()
    fenster = DiagnoseFenster(ip)
    fenster.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose)
    fenster.show()
    return app.exec()
