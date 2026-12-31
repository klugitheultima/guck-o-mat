"""Fenster für `--diagnose`: Bericht über unbekannte Kameras zum Kopieren."""
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .app import programm
from .diagnose import bericht


class _Bote(QObject):
    fertig = Signal(str)


def diagnose_zeigen(ip=None):
    app = programm()
    fenster = QWidget()
    fenster.setWindowTitle("Endoskop – Diagnose")
    fenster.resize(760, 520)
    hinweis = QLabel("Prüfe die Kamera, das dauert bis zu 30 Sekunden …")
    hinweis.setWordWrap(True)
    text = QPlainTextEdit(readOnly=True)
    kopieren = QPushButton("Bericht kopieren")
    kopieren.setEnabled(False)
    aufbau = QVBoxLayout(fenster)
    for teil in (hinweis, text, kopieren):
        aufbau.addWidget(teil)

    def zeigen(ergebnis):
        text.setPlainText(ergebnis)
        hinweis.setText("Fertig. Bitte den Bericht durchlesen und zusammen mit Hersteller und Modell "
                        "auf GitHub als Issue einstellen.")
        kopieren.setEnabled(True)

    def kopiert():
        QGuiApplication.clipboard().setText(text.toPlainText())
        kopieren.setText("Kopiert")

    bote = _Bote()
    bote.fertig.connect(zeigen)
    kopieren.clicked.connect(kopiert)

    def lauf():
        try:
            ergebnis = bericht(ip)
        except Exception as fehler:
            ergebnis = f"Die Diagnose ist fehlgeschlagen: {type(fehler).__name__}: {fehler}"
        try:
            bote.fertig.emit(ergebnis)
        except RuntimeError:
            pass            # Fenster wurde schon geschlossen

    fenster.show()
    threading.Thread(target=lauf, daemon=True).start()
    return app.exec()
