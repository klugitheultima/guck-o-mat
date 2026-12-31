"""Hilfeseite."""
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QListWidget, QListWidgetItem, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from . import NAME, __version__, stil, wlan
from .bausteine import Figur, Logo, knopf, text

GITHUB = "https://github.com/klugitheultima/freies-endoskop"


def springt_zurueck():
    anfang = ("<p>Das WLAN des Endoskops hat kein Internet. Manche Computer wechseln deshalb von allein "
              "wieder ins gewohnte WLAN. Hat das Programm die Verbindung hergestellt, passt es darauf auf "
              "und verbindet neu.</p><p>Passiert es trotzdem immer wieder, schalte für die Zeit der Arbeit "
              "das automatische Verbinden deines gewohnten WLANs aus:</p>")
    if sys.platform == "win32":
        weg = ("Einstellungen, Netzwerk und Internet, WLAN, bekannte Netzwerke verwalten, dein WLAN: "
               "„Automatisch verbinden“ ausschalten.")
    elif sys.platform == "darwin":
        weg = ("Systemeinstellungen, WLAN, „Details“ neben deinem WLAN: „Dieses Netzwerk automatisch "
               "verbinden“ ausschalten.")
    else:
        weg = ("Netzwerksymbol in der Leiste, Netzwerkeinstellungen, Zahnrad neben deinem WLAN: "
               "„Automatisch verbinden“ ausschalten.")
    return f"{anfang}<p><b>{weg}</b></p><p>Danach wieder einschalten nicht vergessen.</p>"


def themen(foto_ordner, video_ordner):
    return [
        ("Verbinden",
         "<ol><li>Schalte das Endoskop ein und warte, bis die WLAN-Anzeige am Griff leuchtet.</li>"
         "<li>Drücke <b>Verbinden</b>. Der Computer wechselt in das WLAN des Endoskops, das dauert bis zu "
         "einer halben Minute.</li>"
         "<li>Fertig? Drücke <b>Trennen</b> oder schließe das Programm. Dein vorheriges WLAN kommt zurück.</li>"
         "</ol><p>Wird das Endoskop nicht gefunden: näher herangehen, aus- und wieder einschalten, "
         "Akku prüfen.</p>"),
        ("WLAN von Hand",
         "<p>Klappt der Wechsel nicht automatisch, wähle das WLAN selbst in den Einstellungen deines "
         "Computers aus.</p>"
         f"<p>Name: <b>{wlan.STANDARD_SSID}</b>, dahinter können noch Zeichen stehen<br>"
         f"Passwort: <b>{wlan.STANDARD_PASSWORT}</b></p>"
         "<p>Drücke danach hier auf <b>Verbinden</b>. Das Programm merkt, dass das Endoskop schon erreichbar ist, "
         "und lässt dein WLAN in Ruhe, auch beim Beenden.</p>"
         "<p>Bei anderen Modellen stehen Name und Passwort in deren Anleitung.</p>"),
        ("Internet",
         "<p>Das Endoskop hat ein eigenes WLAN ohne Internet. Ist dein Computer nur über WLAN online, "
         "bist du währenddessen offline. Nach dem Trennen geht es weiter wie vorher.</p>"
         "<p>Mit einem Netzwerkkabel bleibt das Internet auch während der Arbeit an.</p>"),
        ("Das WLAN springt zurück", springt_zurueck()),
        ("Kein Bild",
         "<p>Das Endoskop zeigt sein Bild nur einer App gleichzeitig. Schließe die App auf dem Handy ganz "
         "oder schalte dort das WLAN aus.</p>"
         "<p>Bleibt es dunkel: Endoskop aus- und einschalten, dann <b>Trennen</b> und neu <b>Verbinden</b>.</p>"),
        ("Tasten", None),
        ("Fotos und Videos",
         "<p>Alles liegt auf deinem Computer:</p>"
         f"<p>Fotos: <b>{foto_ordner}</b><br>Videos: <b>{video_ordner}</b></p>"
         "<p>Setzt das Bild während einer Aufnahme kurz aus, bleibt im Video das letzte Bild stehen. "
         "Nach 30 Sekunden ohne Bild wird die Aufnahme beendet und gespeichert.</p>"),
        ("Diagnose",
         "<p>Dein Endoskop wird nicht erkannt? Die Diagnose prüft, wie es antwortet, und schreibt einen "
         "kurzen Bericht. Verbinde den Computer vorher mit dem WLAN des Endoskops.</p>"
         "<p>Der Bericht bleibt auf deinem Computer, bis du ihn selbst weitergibst.</p>"),
        ("Über", None),
    ]


FIGUREN = {"Verbinden": "verbinden", "Internet": "wlan-weg", "Das WLAN springt zurück": "wlan-weg",
           "Kein Bild": "kein-signal", "Fotos und Videos": "galerie", "Diagnose": "hilfe"}
TASTEN = (("Leertaste", "Foto machen, im Video abspielen oder anhalten"),
          ("R", "Video starten und stoppen"),
          ("F11", "Vollbild ein und aus"),
          ("Esc", "Vollbild verlassen oder eine Seite zurück"),
          ("Pfeil links, rechts", "vorherige oder nächste Aufnahme"),
          ("F1", "Hilfe öffnen"),
          ("Tab, Eingabe", "Knöpfe ohne Maus bedienen"))


def halbfett(inhalt):
    """Barlow liegt nur bis Halbfett bei; <b> würde Qt künstlich verdicken."""
    return inhalt.replace("<b>", "<span style='font-weight:600'>").replace("</b>", "</span>")


def absaetze(inhalt):
    """Qt vererbt den Zeilenabstand nicht, er muss an jeden Absatz."""
    stil_text = "style='line-height:125%; margin-top:0; margin-bottom:12px'"
    inhalt = halbfett(inhalt).replace("<p>", f"<p {stil_text}>").replace("<li>", f"<li {stil_text}>")
    return inhalt.replace("<ol>", "<ol style='margin-left:-14px; margin-top:0'>")


class Hilfe(QWidget):
    zurueck = Signal()
    diagnose = Signal()

    def __init__(self, foto_ordner, video_ordner):
        super().__init__()
        self.liste = QListWidget()
        self.liste.setObjectName("themen")
        self.liste.setFixedWidth(250)
        self.seiten = QStackedWidget()
        for titel, inhalt in themen(foto_ordner, video_ordner):
            self.liste.addItem(QListWidgetItem(titel))
            self.seiten.addWidget(self._seite(titel, inhalt))
        self.liste.currentRowChanged.connect(self.seiten.setCurrentIndex)
        self.liste.setCurrentRow(0)
        kopf = QHBoxLayout()
        kopf.addWidget(knopf("Kamera", self.zurueck.emit, None, "zurueck", "Zurück zum Livebild (Esc)"))
        kopf.addSpacing(20)
        kopf.addWidget(text("Hilfe", "titel", False), 1)
        mitte = QHBoxLayout()
        mitte.setSpacing(20)
        mitte.addWidget(self.liste)
        mitte.addWidget(self.seiten, 1)
        block = QWidget()
        block.setMaximumWidth(1120)
        ganz = QHBoxLayout(self)
        ganz.setContentsMargins(0, 0, 0, 0)
        ganz.addStretch(1)
        ganz.addWidget(block, 100)
        ganz.addStretch(1)
        aufbau = QVBoxLayout(block)
        aufbau.setContentsMargins(20, 12, 20, 20)
        aufbau.setSpacing(14)
        aufbau.addLayout(kopf)
        aufbau.addLayout(mitte, 1)

    def _seite(self, titel, inhalt):
        innen = QFrame()
        innen.setObjectName("karte")
        aufbau = QVBoxLayout(innen)
        aufbau.setContentsMargins(36, 30, 36, 30)
        aufbau.setSpacing(16)
        kopf = QHBoxLayout()
        kopf.addWidget(text(titel, "titel"), 1)
        if titel in FIGUREN and stil.figur_da(FIGUREN[titel]):
            kopf.addWidget(Figur(FIGUREN[titel], 104))
        aufbau.addLayout(kopf)
        if titel == "Tasten":
            aufbau.addLayout(self._tasten())
        elif titel == "Über":
            self._ueber(aufbau)
        else:
            # Zeilenabstand über HTML, QLabel kennt ihn im Stylesheet nicht.
            fliess = text(f"{absaetze(inhalt)}", "lauftext")
            fliess.setTextFormat(Qt.TextFormat.RichText)
            fliess.setMaximumWidth(740)
            aufbau.addWidget(fliess)
        if titel == "Diagnose":
            zeile = QHBoxLayout()
            zeile.addWidget(knopf("Diagnose starten", self.diagnose.emit, "haupt"))
            zeile.addStretch(1)
            aufbau.addLayout(zeile)
        rahmen = QScrollArea()
        rahmen.setWidgetResizable(True)
        rahmen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        huelle = QWidget()
        aussen = QVBoxLayout(huelle)
        aussen.setContentsMargins(0, 0, 0, 0)
        aussen.addWidget(innen)
        aussen.addStretch(1)
        rahmen.setWidget(huelle)
        return rahmen

    @staticmethod
    def _tasten():
        gitter = QGridLayout()
        gitter.setHorizontalSpacing(28)
        gitter.setVerticalSpacing(14)
        for zeile, (taste, zweck) in enumerate(TASTEN):
            links = text(taste, umbruch=False)
            links.setStyleSheet(f"background: {stil.TIEF}; border-radius: 6px; padding: 6px 12px; "
                                "font-size: 16px; font-weight: 600;")
            gitter.addWidget(links, zeile, 0, Qt.AlignmentFlag.AlignLeft)
            gitter.addWidget(text(zweck, "lauftext"), zeile, 1)
        gitter.setColumnStretch(1, 1)
        return gitter

    @staticmethod
    def _ueber(aufbau):
        aufbau.addWidget(Logo(230, 0.95))
        fliess = text(absaetze(f"<p>{NAME}, Version {__version__}<br>"
                      "Freies Programm von Schriimo für WLAN-Endoskope. Ohne Werbung, ohne Datensammeln, "
                      "ohne Internetzugriff.</p>"
                      f"<p>Quelltext und Hilfe: <a href='{GITHUB}' style='color:{stil.KREIDE}'>"
                      f"{GITHUB.removeprefix('https://')}</a></p>"
                      "<p>MIT-Lizenz, das Schriimo-Logo ist davon ausgenommen. Schrift: Barlow (OFL).<br>"
                      "Keine Verbindung zu KS Tools oder inskam.</p>"), "lauftext")
        fliess.setTextFormat(Qt.TextFormat.RichText)
        fliess.setOpenExternalLinks(True)
        fliess.setMaximumWidth(740)
        aufbau.addWidget(fliess)

    def zeige_thema(self, titel):
        for zeile in range(self.liste.count()):
            if self.liste.item(zeile).text() == titel:
                self.liste.setCurrentRow(zeile)
