"""Farben, Schrift, Symbole und Aussehen. Vorgaben: docs/OBERFLAECHE.md"""
import os
import sys
from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from . import NAME

TIEF, PETROL, HELL = "#10313A", "#1A4752", "#2B6270"
KREIDE, LICHT, ROT = "#EDF4F2", "#FFD166", "#E5484D"
MATT = "#A9C0C2"            # Kreide auf Petrol, gedämpft für Nebentexte

DATEN = os.path.join(getattr(sys, "_MEIPASS",
                             os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data")

QSS = f"""
QWidget {{ background: {TIEF}; color: {KREIDE}; }}
QLabel, QCheckBox {{ background: transparent; }}
QLabel[art="titel"] {{ font-size: 28px; font-weight: 600; }}
QLabel[art="untertitel"] {{ font-size: 21px; font-weight: 600; }}
QLabel[art="matt"] {{ color: {MATT}; }}
QLabel[art="lauftext"] {{ font-size: 18px; }}
QWidget#schiene, QFrame#karte {{ background: {PETROL}; }}
QFrame#karte {{ border-radius: 12px; }}
QPushButton {{ background: {PETROL}; border: 2px solid transparent; border-radius: 10px;
    padding: 0 16px; min-height: 44px; font-size: 16px; font-weight: 500; }}
QPushButton:hover {{ background: {HELL}; }}
QPushButton:pressed {{ background: {TIEF}; }}
QPushButton:focus {{ border-color: {KREIDE}; }}
QPushButton:disabled {{ color: #6F9198; background: {PETROL}; }}
QPushButton[art="schiene"] {{ text-align: left; padding-left: 8px; padding-right: 4px; }}
QPushButton[art="umriss"] {{ background: transparent; border-color: {HELL}; }}
QPushButton[art="umriss"]:hover {{ background: {HELL}; }}
QPushButton[art="umriss"]:focus {{ border-color: {KREIDE}; }}
QPushButton[art="haupt"] {{ background: {LICHT}; color: {TIEF}; font-weight: 600; }}
QPushButton[art="haupt"]:hover {{ background: #FFDC8A; }}
QPushButton[art="haupt"]:disabled {{ background: {HELL}; color: {MATT}; }}
QPushButton[art="rot"] {{ background: {ROT}; font-weight: 600; }}
QPushButton[art="rot"]:hover {{ background: #EC6468; }}
QPushButton[art="filter"] {{ background: transparent; }}
QPushButton[art="filter"]:hover {{ background: {PETROL}; }}
QPushButton[art="filter"]:checked {{ background: {HELL}; font-weight: 600; }}
QPushButton[art="filter"]:focus, QPushButton[art="haupt"]:focus, QPushButton[art="rot"]:focus {{ border-color: {KREIDE}; }}
QLineEdit, QPlainTextEdit {{ background: {PETROL}; border: 2px solid {HELL}; border-radius: 8px;
    padding: 6px 10px; selection-background-color: {LICHT}; selection-color: {TIEF}; }}
QLineEdit {{ min-height: 32px; font-size: 16px; }}
QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {KREIDE}; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget#netze, QListWidget#themen {{ font-size: 16px; }}
QListWidget#netze {{ background: {PETROL}; border-radius: 8px; padding: 4px; }}
QListWidget#netze::item, QListWidget#themen::item {{ min-height: 44px; padding-left: 12px; border-radius: 8px;
    border: 2px solid transparent; }}
QListWidget#netze::item:hover, QListWidget#themen::item:hover {{ background: {PETROL}; }}
QListWidget#netze::item:selected, QListWidget#themen::item:selected {{ background: {HELL}; color: {KREIDE}; }}
QListWidget#themen:focus::item:selected {{ border-color: {KREIDE}; }}
QMenu {{ background: {PETROL}; border: 1px solid {HELL}; padding: 6px; font-size: 16px; }}
QMenu::item {{ padding: 11px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: {HELL}; }}
QCheckBox {{ font-size: 16px; spacing: 10px; min-height: 36px; }}
QCheckBox::indicator {{ width: 20px; height: 20px; border: 2px solid {MATT}; border-radius: 5px; background: {TIEF}; }}
QCheckBox::indicator:checked {{ background: {KREIDE}; border: 6px solid {HELL}; width: 12px; height: 12px; }}
QCheckBox:focus {{ color: white; text-decoration: underline; }}
QToolTip {{ background: {PETROL}; color: {KREIDE}; border: 1px solid {HELL}; padding: 6px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 14px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {HELL}; border-radius: 5px; min-height: 48px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
"""


@lru_cache(maxsize=None)
def _svg(name):
    with open(os.path.join(DATEN, name), "rb") as datei:
        return datei.read().decode("utf-8")


@lru_cache(maxsize=None)
def _zeichner(name, farbe):
    text = _svg(name).replace("#ffffff", farbe).replace("#fff", farbe)
    return QSvgRenderer(QByteArray(text.encode("utf-8")))


def male_symbol(maler, name, farbe, ziel):
    _zeichner(f"symbole/{name}.svg", farbe).render(maler, QRectF(ziel))


# Ersatz aus data/symbole/, falls eine Figur fehlt
ERSATZ = {"verbinden": "wlan", "aufnahme": "video", "leer": "galerie", "wlan-weg": "wlan",
          "kein-signal": "info", "endoskop": "foto", "bild": "info", "fertig": "info",
          "bestes-foto": "foto", "glaetten": "info"}


@lru_cache(maxsize=None)
def _figur_datei(name, klein, dunkel):
    groessen = ("-klein", "") if klein else ("", "-klein")
    for groesse in groessen:
        datei = f"figuren/{name}{groesse}{'-dunkel' if dunkel else ''}.svg"
        if os.path.exists(os.path.join(DATEN, datei)):
            return datei
    return None


def figur_da(name):
    return _figur_datei(name, False, False) is not None


def male_figur(maler, name, ziel, farbe=KREIDE, aktiv=True):
    """Zweifarbige Figur im Quadrat ziel, sonst das einfache Symbol in farbe."""
    ziel = QRectF(ziel)
    datei = _figur_datei(name, ziel.width() <= 48, farbe == TIEF)
    if datei is None:
        rand = ziel.width() * 0.14
        male_symbol(maler, ERSATZ.get(name, name), farbe, ziel.adjusted(rand, rand, -rand, -rand))
        return
    zeichner = _zeichner(datei, "#fff")
    groesse = QSizeF(zeichner.viewBoxF().size()).scaled(ziel.size(), Qt.AspectRatioMode.KeepAspectRatio)
    alt = maler.opacity()
    maler.setOpacity(alt * (1 if aktiv else 0.4))
    zeichner.render(maler, QRectF(ziel.center().x() - groesse.width() / 2,
                                  ziel.center().y() - groesse.height() / 2, groesse.width(), groesse.height()))
    maler.setOpacity(alt)


@lru_cache(maxsize=None)
def figur(name, pixel):
    """QIcon einer Figur, gesperrte Knöpfe bekommen sie blass."""
    ergebnis = QIcon()
    for modus, aktiv in ((QIcon.Mode.Normal, True), (QIcon.Mode.Disabled, False)):
        for faktor in (1, 2):
            bild = QPixmap(pixel * faktor, pixel * faktor)
            bild.fill(Qt.GlobalColor.transparent)
            maler = QPainter(bild)
            maler.setRenderHint(QPainter.RenderHint.Antialiasing)
            maler.scale(faktor, faktor)
            male_figur(maler, name, QRectF(0, 0, pixel, pixel), KREIDE if aktiv else "#6F9198", aktiv)
            maler.end()
            bild.setDevicePixelRatio(faktor)
            ergebnis.addPixmap(bild, modus)
    return ergebnis


def male_logo(maler, ziel):
    _zeichner("schriimo.svg", KREIDE).render(maler, QRectF(ziel))


def logo_verhaeltnis():
    groesse = _zeichner("schriimo.svg", KREIDE).viewBoxF()
    return groesse.width() / groesse.height()


@lru_cache(maxsize=None)
def symbol(name, farbe=KREIDE):
    ergebnis = QIcon()
    for modus, ton in ((QIcon.Mode.Normal, farbe), (QIcon.Mode.Disabled, "#6F9198")):
        for pixel in (24, 48, 72):
            bild = QPixmap(pixel, pixel)
            bild.fill(Qt.GlobalColor.transparent)
            maler = QPainter(bild)
            male_symbol(maler, name, ton, QRectF(0, 0, pixel, pixel))
            maler.end()
            ergebnis.addPixmap(bild, modus)
    return ergebnis


def schrift(pixel, fett=False):
    neu = QFont("Barlow")
    neu.setPixelSize(pixel)
    neu.setWeight(QFont.Weight.DemiBold if fett else QFont.Weight.Medium)
    return neu


def programm():
    """QApplication mit Aussehen, Schrift und Symbol."""
    # Endoskopvideos sind klein; Hardware-Dekoder machen je nach Treiber nur Ärger.
    os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", ",")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("endoskop")
    app.setApplicationDisplayName(NAME)
    app.setDesktopFileName("endoskop")
    app.setStyle("Fusion")
    for schnitt in ("Regular", "Medium", "SemiBold"):
        QFontDatabase.addApplicationFont(os.path.join(DATEN, "schrift", f"Barlow-{schnitt}.ttf"))
    grund = QFont("Barlow")
    grund.setPixelSize(15)
    app.setFont(grund)
    farben = QPalette()
    rolle = QPalette.ColorRole
    for ziel, farbe in ((rolle.Window, TIEF), (rolle.Base, PETROL), (rolle.Button, PETROL),
                        (rolle.WindowText, KREIDE), (rolle.Text, KREIDE), (rolle.ButtonText, KREIDE),
                        (rolle.Highlight, HELL), (rolle.HighlightedText, KREIDE), (rolle.Link, KREIDE),
                        (rolle.PlaceholderText, MATT)):
        farben.setColor(ziel, QColor(farbe))
    app.setPalette(farben)
    app.setStyleSheet(QSS)
    app.setWindowIcon(QIcon(os.path.join(DATEN, "endoskop.png")))
    return app
