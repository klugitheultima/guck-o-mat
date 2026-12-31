"""Hauptfenster: Livebild, Bedienspalte, Verbindung, Foto und Video."""
import io
import os
import signal
import threading
import time
from collections import deque

from PIL import Image
from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QApplication, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QStackedWidget, QVBoxLayout, QWidget)

from . import kamera as kamera_modul
from . import NAME, stil, wlan
from .aufnahme import Aufnahme, AufnahmeFehler, speichere_ableger, speichere_foto, umformen
from .bausteine import (Bildflaeche, Bote, Dialog, Logo, RundKnopf, Schalter, Statusschild, knopf, text, zeit_text,
                        zu_qimage)
from .bestes_foto import FotoFehler, bestes_foto
from .bildfeld import NEUTRAL, Bildfeld
from .bildverbesserung import Verbesserer
from .galerie import Galerie
from .griff import Griff
from .guete import Bildtakt, Signalguete
from .hilfe import Hilfe
from .protokolle import RohTcp
from .startseite import INTERNET, Startseite
from .stil import programm

KAMERA, GALERIE, HILFE = range(3)
FOTO_BILDER, FOTO_SPANNE = 8, 0.8      # so viele der letzten Bilder kommen ins „Beste Foto“, höchstens so alt


class NurOriginal(AufnahmeFehler):
    """Das Original ist gespeichert, nur die errechnete Fassung fehlt."""


class WlanDialog(Dialog):
    """Anderes WLAN auswählen, für andere Kameramodelle."""

    def __init__(self, eltern, netze):
        super().__init__(eltern, "Anderes WLAN wählen", "Wähle das WLAN deines Endoskops aus.",
                         (("Verbinden", "haupt"), ("Abbrechen", None)))
        self.liste = QListWidget()
        self.liste.setObjectName("netze")
        self.liste.setFixedHeight(206)
        for ssid, staerke in netze:
            eintrag = QListWidgetItem(stil.symbol("wlan"), f"{ssid}   {staerke} %")
            eintrag.setData(Qt.ItemDataRole.UserRole, ssid)
            self.liste.addItem(eintrag)
        self.name, self.passwort = QLineEdit(), QLineEdit()
        self.passwort.setPlaceholderText("leer lassen, wenn keines nötig ist")
        self.liste.currentItemChanged.connect(
            lambda neu, _alt: neu and self.name.setText(neu.data(Qt.ItemDataRole.UserRole)))
        self.name.textChanged.connect(lambda inhalt: self.knoepfe[0].setEnabled(bool(inhalt.strip())))
        self.knoepfe[0].setEnabled(False)
        self.mitte.setSpacing(8)
        for teil in (self.liste, text("Name des WLANs"), self.name,
                     text("Passwort, es steht in der Anleitung des Endoskops"), self.passwort):
            self.mitte.addWidget(teil)
        self.liste.setFocus()


class Fenster(QWidget):
    bild_bereit = Signal()

    def __init__(self, test=False, ip=None, protokoll=None, foto_ordner=None, video_ordner=None,
                 einstellungen=None):
        super().__init__()
        self.setWindowTitle(NAME)
        self.setMinimumSize(900, 640)
        self.resize(1200, 780)
        # Das Fenster hält den Fokus, damit die Leertaste beim Start nicht einen Knopf trifft.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.test, self.ip, self.protokoll = test, ip, protokoll
        orte = QStandardPaths.StandardLocation
        self.foto_ordner = foto_ordner or self._ordner(orte.PicturesLocation, "Bilder")
        self.video_ordner = video_ordner or self._ordner(orte.MoviesLocation, "Videos")
        self.einstellungen = QSettings(einstellungen or os.path.join(
            QStandardPaths.writableLocation(orte.AppConfigLocation), "einstellungen.ini"),
            QSettings.Format.IniFormat)

        self.zustand = "getrennt"      # getrennt | verbindet | verbunden | trennt
        self.bild_da = self.kamera_ok = False
        self.kamera = None
        self.kamera_nr = 0
        self.griff = None              # Tasten am Endoskop
        self.schnittstelle = None
        self.jpeg = None
        self.letzte = deque(maxlen=FOTO_BILDER)
        self._foto_sperre = threading.Lock()
        self.kamera_groesse = None
        self.drehung = 0
        self.gespiegelt = False
        self.aufnahme = None
        self.aufnahmen_offen = []
        self.wlan_geaendert = False
        self.wlan_vorher = None
        self.waechter = None
        self.wlan_text = ""
        self.kurz_text = ""
        self.kabel = None
        self.guete, self.takt = Signalguete(), Bildtakt()
        self.hinweis_gezeigt = False
        self.schliesst = self.fertig = False

        self.bote = Bote()
        self.bild_bereit.connect(self._bild_zeigen, Qt.ConnectionType.QueuedConnection)
        self._bild_sperre = threading.Lock()
        self._bild_neu = threading.Event()
        self._bild_fertig = None
        self._bild_schluss = False

        self.galerie = Galerie(self.bote, self.foto_ordner, self.video_ordner,
                               lambda: {a.pfad for a in self.aufnahmen_offen})
        self.galerie.zurueck.connect(self.zeige_kamera)
        self.hilfe = Hilfe(self.foto_ordner, self.video_ordner)
        self.hilfe.zurueck.connect(self.zeige_kamera)
        self.hilfe.diagnose.connect(self.diagnose)
        self.seiten = QStackedWidget()
        for seite in (self._kamera_seite(), self.galerie, self.hilfe):
            self.seiten.addWidget(seite)
        aufbau = QVBoxLayout(self)
        aufbau.setContentsMargins(0, 0, 0, 0)
        aufbau.addWidget(self.seiten)

        self.tasten = {}
        for taste, aktion in (("Space", self._leertaste), ("Return", self._eingabe), ("Enter", self._eingabe),
                              ("R", self.aufnahme_umschalten), ("F1", self.zeige_hilfe),
                              ("F11", self.vollbild), ("Esc", self._zurueck),
                              ("Left", lambda: self._pfeil(-1)),
                              ("Right", lambda: self._pfeil(1)),
                              ("Delete", self.galerie.werkbank.loeschtaste),
                              ("Ctrl+Z", self.galerie.werkbank.rueckgaengig)):
            kuerzel = QShortcut(QKeySequence(taste), self)
            kuerzel.setAutoRepeat(False)
            kuerzel.activated.connect(aktion)
            self.tasten[taste] = kuerzel
        for stapel in (self.seiten, self.galerie.stapel):
            stapel.currentChanged.connect(self._tasten_anpassen)
        self._tasten_anpassen()

        self.uhr = QTimer(self, interval=250)
        self.uhr.timeout.connect(self._takt)
        self.uhr.start()
        self.signal_uhr = QTimer(self, interval=2000)
        self.signal_uhr.timeout.connect(self._signal_messen)
        self.signal_faden = None
        self.kurz_uhr = QTimer(self, singleShot=True, interval=4000)
        self.kurz_uhr.timeout.connect(self._kurz_vorbei)
        self._bild_faden = threading.Thread(target=self._bild_schleife, name="livebild", daemon=True)
        self._bild_faden.start()
        self.vorbereitung = None if test else self.bote.hintergrund(wlan.aufraeumen)
        self.internet_uhr = QTimer(self, interval=5000)
        self.internet_uhr.timeout.connect(self._internet_pruefen)
        self.internet_uhr.start()
        self.internet_faden = None
        self._internet_pruefen()
        self._knoepfe()
        self.setFocus()

    @staticmethod
    def _ordner(ort, ersatz):
        return os.path.join(QStandardPaths.writableLocation(ort)
                            or os.path.join(os.path.expanduser("~"), ersatz), "Endoskop")

    # --- Aufbau ---------------------------------------------------------

    def _kamera_seite(self):
        self.flaeche = Bildflaeche()
        self.schild = Statusschild(self.flaeche)
        self.bildfeld = Bildfeld(self.einstellungen.value("bild", "", type=str))
        self.bildfeld.geaendert.connect(self._bild_geaendert)
        self.bildfeld.hide()
        self.flaeche.gerollt.connect(
            lambda stufen, punkt: self.bild_da and self.bildfeld.rollen(stufen, punkt, self._ausrichtung()))
        self.flaeche.gezogen.connect(lambda weg: self.bildfeld.ziehen(weg, self._ausrichtung()))
        self.k_zoom = knopf("", self.bildfeld.zoom_zurueck, tipp="Wieder das ganze Bild zeigen")
        self.k_zoom.setParent(self.flaeche)
        self.k_zoom.hide()
        self.start = Startseite(self.verbinden)
        self.haupt = QStackedWidget()
        self.haupt.addWidget(self.start)
        self.haupt.addWidget(self.flaeche)

        self.k_galerie = knopf("Galerie", self.zeige_galerie, "schiene", None, "Fotos und Videos ansehen", figur="galerie")
        self.k_drehen = knopf("Drehen", self.drehen, "schiene", None, "Bild um 90 Grad drehen", figur="drehen")
        self.k_spiegeln = knopf("Spiegeln", self.spiegeln, "schiene", None, "Links und rechts tauschen", figur="spiegeln")
        self.k_vollbild = knopf("Vollbild", self.vollbild, "schiene", None, "F11, zurück mit Esc", figur="vollbild")
        self.k_bild = knopf("Bild", self._bildfeld_umschalten, "schiene", None,
                            "Dunkle Stellen aufhellen, schärfer stellen, zoomen", figur="bild")
        self.k_bild.setCheckable(True)
        self.k_bestes = Schalter("Bestes Foto", lambda an: self.einstellungen.setValue("bestes_foto", an), schmal=True)
        self.k_bestes.setChecked(self.einstellungen.value("bestes_foto", True, type=bool))
        self.k_bestes.setToolTip("Rechnet aus mehreren Bildern ein schärferes Foto. Das Original wird immer mitgespeichert.")
        self.k_foto = RundKnopf("Foto", "foto", 120, self.foto, "haupt", ring=True, tipp="Leertaste")
        self.k_video = RundKnopf("Video", "aufnahme", 84, self.aufnahme_umschalten, tipp="Taste R")
        self.k_trennen = knopf("Trennen", self.trennen, "schiene", None,
                               "Endoskop trennen, das vorherige WLAN kommt zurück", figur="trennen")
        self.k_hilfe = knopf("Hilfe", self.zeige_hilfe, "schiene", None, "Anleitung öffnen (F1)", figur="hilfe")
        richtlinie = self.k_trennen.sizePolicy()
        richtlinie.setRetainSizeWhenHidden(True)
        self.k_trennen.setSizePolicy(richtlinie)

        schiene = QWidget()
        schiene.setObjectName("schiene")
        schiene.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        schiene.setFixedWidth(172)
        spalte = QVBoxLayout(schiene)
        spalte.setContentsMargins(12, 8, 12, 12)
        spalte.setSpacing(2)
        for teil in (self.k_galerie, self.k_bild, self.k_drehen, self.k_spiegeln, self.k_vollbild):
            spalte.addWidget(teil)
        spalte.addStretch(1)
        spalte.addWidget(self.k_foto, 0, Qt.AlignmentFlag.AlignHCenter)
        spalte.addSpacing(2)
        spalte.addWidget(self.k_bestes)
        spalte.addSpacing(4)
        spalte.addWidget(self.k_video, 0, Qt.AlignmentFlag.AlignHCenter)
        spalte.addStretch(1)
        spalte.addWidget(self.k_trennen)
        spalte.addWidget(self.k_hilfe)
        spalte.addSpacing(6)
        spalte.addWidget(Logo(84, 0.5), 0, Qt.AlignmentFlag.AlignHCenter)

        seite = QWidget()
        aufbau = QHBoxLayout(seite)
        aufbau.setContentsMargins(0, 0, 0, 0)
        aufbau.setSpacing(0)
        aufbau.addWidget(self.haupt, 1)
        aufbau.addWidget(self.bildfeld)
        aufbau.addWidget(schiene)
        return seite

    # --- Anzeige --------------------------------------------------------

    def _fehler(self, titel, inhalt):
        Dialog(self, titel, str(inhalt)).waehlen()

    def _knoepfe(self):
        verbunden = self.zustand == "verbunden"
        frei = not self.schliesst
        self.haupt.setCurrentIndex(1 if verbunden or self.schliesst else 0)
        self.start.k_verbinden.setEnabled(self.zustand == "getrennt" and frei)
        self.start.k_verbinden.setze({"verbindet": "Verbinde …", "trennt": "Trenne …"}.get(self.zustand, "Verbinden"),
                                     leds="laeuft" if self.zustand == "verbindet" else "aus")
        self.k_trennen.setVisible(verbunden and frei)
        self.k_bild.setEnabled(verbunden and frei)
        self.bildfeld.setVisible(self.k_bild.isChecked() and verbunden and frei)
        for teil in (self.k_foto, self.k_bestes, self.k_drehen, self.k_spiegeln):
            teil.setEnabled(self.bild_da and frei)
        self.k_foto.setze(leds="an" if self.bild_da else "laeuft"
                          if verbunden or self.zustand == "verbindet" else "aus")
        laeuft = self.aufnahme is not None
        self.k_video.setEnabled((self.bild_da or laeuft) and frei)
        self.k_video.setze("Stopp" if laeuft else "Video", "stopp" if laeuft else "aufnahme",
                           "rot" if laeuft else "ruhig")
        self.setWindowTitle(f"{NAME}, Aufnahme läuft" if laeuft else NAME)
        self._takt()

    def _takt(self):
        zeit = zeit_text(self.aufnahme.dauer) if self.aufnahme else ""
        self.flaeche.setze(aufnahme_text=zeit)
        self._status()
        if self.seiten.currentIndex() == GALERIE:
            self.galerie.zeige_aufnahme(f"Aufnahme läuft  {zeit}" if zeit else "")

    def _status(self):
        grund = ""
        if self.bild_da:
            grund = "Verbunden" + (", {}x{}".format(*self.kamera_groesse) if self.kamera_groesse else "")
            if self.bildfeld.name:
                grund += f", Bild: {self.bildfeld.name}"
        warnung = ""
        if self.bild_da and self.takt.stockt(time.monotonic()):
            warnung = "Bild stockt"
        elif self.guete.stufe == 1:
            warnung = "WLAN schwach"
        if self.zustand == "verbunden" and not self.schliesst:
            self.schild.setze(self.kurz_text or self.wlan_text or grund, warnung,
                              self.guete.stufe, self.guete.text)
        else:
            self.schild.setze("")
        if self.zustand == "verbindet":
            self.start.status.setText("Das dauert bis zu\neiner halben Minute.")
        else:
            self.start.status.setText(self.kurz_text)

    def _kurz(self, inhalt):
        """Meldung, die nach ein paar Sekunden wieder verschwindet."""
        self.kurz_text = inhalt
        self.kurz_uhr.start()
        self._status()

    def _kurz_vorbei(self):
        self.kurz_text = ""
        self._status()

    def zeige_kamera(self):
        self.galerie.nummer += 1       # laufende Vorschauen abbrechen
        self.galerie.anhalten()
        self.seiten.setCurrentIndex(KAMERA)
        self.setFocus()

    def zeige_galerie(self):
        if not self.schliesst:
            self.seiten.setCurrentIndex(GALERIE)
            self.galerie.neu_laden()
            self._takt()

    def zeige_hilfe(self):
        if not self.schliesst:
            if self.galerie.speichert:
                return
            self.galerie.anhalten()
            self.seiten.setCurrentIndex(HILFE)
            self.hilfe.liste.setFocus()

    def _tasten_anpassen(self, *_):
        blaettern = self.seiten.currentIndex() == GALERIE and (self.galerie.im_betrachter or self.galerie.in_werkbank)
        for taste in ("Left", "Right"):
            self.tasten[taste].setEnabled(blaettern)
        for taste in ("Delete", "Ctrl+Z"):
            self.tasten[taste].setEnabled(self.seiten.currentIndex() == GALERIE and self.galerie.in_werkbank)

    def _pfeil(self, richtung):
        if self.galerie.in_werkbank:
            self.galerie.werkbank.pfeil(richtung)
        else:
            self.galerie.betrachter.blaettern(richtung)

    def _knopf_mit_fokus(self):
        ziel = self.focusWidget()
        return ziel if isinstance(ziel, QAbstractButton) and ziel.isVisible() and ziel.isEnabled() else None

    def _leertaste(self):
        if self._knopf_mit_fokus():
            self._knopf_mit_fokus().click()
        elif self.seiten.currentIndex() == KAMERA:
            self.foto()
        elif self.seiten.currentIndex() == GALERIE and self.galerie.im_betrachter:
            self.galerie.betrachter.umschalten()
        elif self.seiten.currentIndex() == GALERIE and self.galerie.in_werkbank:
            self.galerie.werkbank.umschalten()

    def _eingabe(self):
        if self.galerie.werkbank.marken.schreibt:
            self.galerie.werkbank.marken.text_fertig()
        elif self._knopf_mit_fokus():
            self._knopf_mit_fokus().click()
        elif self.seiten.currentIndex() == GALERIE and self.galerie.stapel.currentIndex() == 0:
            self.galerie.oeffne_auswahl()

    def vollbild(self):
        voll = not self.isFullScreen()
        self.showFullScreen() if voll else self.showNormal()
        self.k_vollbild.setText("  Fenster" if voll else "  Vollbild")

    def _zurueck(self):
        if self.isFullScreen():
            self.vollbild()
        elif self.seiten.currentIndex() == GALERIE and self.galerie.im_betrachter:
            self.galerie.zeige_liste()
        elif self.seiten.currentIndex() == GALERIE and self.galerie.in_werkbank:
            self.galerie.werkbank.schliessen()
        else:
            self.zeige_kamera()

    # --- Livebild -------------------------------------------------------

    def _neues_bild(self, nummer, jpeg, zeit):
        """Läuft im Kamera-Thread."""
        if nummer != self.kamera_nr:
            return
        self.jpeg = jpeg
        self.letzte.append((zeit, jpeg))
        self.takt.bild(zeit)
        aufnahme = self.aufnahme
        if aufnahme:
            aufnahme.bild(jpeg, self.drehung, self.gespiegelt)
        self._bild_neu.set()

    def _bild_schleife(self):
        """Dekodiert immer nur das neueste Bild; höchstens ein Signal ist unterwegs."""
        verbesserer, nummer = Verbesserer(), None
        while True:
            self._bild_neu.wait()
            self._bild_neu.clear()
            if self._bild_schluss:
                return
            jpeg = self.jpeg
            if nummer != self.kamera_nr:
                nummer = self.kamera_nr
                verbesserer.zuruecksetzen()
            if jpeg is None:
                continue
            try:
                try:
                    roh = verbesserer.verarbeite(jpeg, self.bildfeld.anzeige)
                except OSError:
                    raise
                except Exception:      # die Verbesserung darf nie das Livebild kosten
                    roh = Image.open(io.BytesIO(jpeg)).convert("RGB")
                bild = zu_qimage(umformen(roh, self.drehung, self.gespiegelt))
            except Exception:
                continue               # beschädigtes Bild, das nächste kommt gleich
            with self._bild_sperre:
                wartet = self._bild_fertig is not None
                self._bild_fertig = bild, roh.size
            if not wartet:
                try:
                    self.bild_bereit.emit()
                except RuntimeError:
                    return             # Fenster ist schon weg

    def _bild_zeigen(self):
        with self._bild_sperre:
            fertig, self._bild_fertig = self._bild_fertig, None
        if fertig is None or self.jpeg is None:
            return
        bild, groesse = fertig
        self.flaeche.bild = bild
        if self.zustand == "verbunden" and self.kamera_ok and (
                not self.bild_da or groesse != self.kamera_groesse):
            self.bild_da, self.kamera_groesse = True, groesse
            self.flaeche.text = ""
            self._knoepfe()
        self.flaeche.update()

    def drehen(self):
        self.drehung = (self.drehung + (270 if self.gespiegelt else 90)) % 360
        self._bild_neu.set()

    def spiegeln(self):
        self.gespiegelt = not self.gespiegelt
        self._bild_neu.set()

    def _ausrichtung(self):
        return self.drehung, self.gespiegelt

    def _bildfeld_umschalten(self):
        self.bildfeld.setVisible(self.k_bild.isChecked())

    def _bild_geaendert(self):
        self._bild_neu.set()
        self.einstellungen.setValue("bild", self.bildfeld.speichertext())
        self._zoom_zeigen()
        self._status()

    def _zoom_zeigen(self):
        zoom = self.bildfeld.einstellungen.zoom
        self.k_zoom.setText(f"Zoom {zoom:.1f}x, ganzes Bild".replace(".", ","))
        self.k_zoom.adjustSize()
        self.k_zoom.move(self.flaeche.width() - self.k_zoom.width() - 16, 12)
        self.k_zoom.setVisible(zoom > 1)

    # --- Verbinden ------------------------------------------------------

    def _internet_pruefen(self):
        """Läuft alle paar Sekunden, damit ein eingestecktes Kabel gleich auffällt."""
        if (self.zustand != "getrennt" or self.schliesst or self.seiten.currentIndex() != KAMERA
                or self.internet_faden and self.internet_faden.is_alive()):
            return
        def fertig(kabel, _fehler):
            self.kabel = kabel
            self.start.zeige_internet(kabel)
        self.internet_faden = self.bote.hintergrund(wlan.internet_ueber_kabel, fertig)

    def verbinden(self):
        if self.schliesst or self.zustand != "getrennt":
            return
        if self.test:
            self._kamera_starten(None)
            return
        self._setze_zustand("verbindet")

        def schon_erreichbar():
            if self.vorbereitung:
                self.vorbereitung.join()
            return kamera_modul.erreichbar(self.ip or kamera_modul.KAMERA_IP, timeout=2.0)

        def fertig(erreichbar, _fehler):
            if self.schliesst:
                return
            if erreichbar:             # Kamera liefert schon Bilder: WLAN nicht anfassen
                self._kamera_starten(None)
            elif self._internet_bestaetigt():
                self._wlan_verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)
            elif not self.schliesst:
                self._setze_zustand("getrennt")
        self.bote.hintergrund(schon_erreichbar, fertig)

    def _internet_bestaetigt(self):
        if (self.kabel is not False or self.hinweis_gezeigt
                or self.einstellungen.value("internet_hinweis_aus", False, type=bool)):
            return True
        dialog = Dialog(self, "Kurz ohne Internet",
                        INTERNET[False][1] + "\n\nNach dem Trennen kommt dein WLAN von allein zurück.",
                        (("Verbinden", "haupt"), ("Abbrechen", None)), haken="Nicht mehr anzeigen",
                        figur="wlan-weg")
        if dialog.waehlen() != 0 or self.schliesst:
            return False
        self.hinweis_gezeigt = True
        if dialog.haken.isChecked():
            self.einstellungen.setValue("internet_hinweis_aus", True)
        return True

    def _setze_zustand(self, zustand):
        self.zustand = zustand
        self._knoepfe()

    def _wlan_verbinden(self, ssid, passwort):
        self._setze_zustand("verbindet")
        self.bote.hintergrund(lambda: self._wlan_arbeit(ssid, passwort), self._wlan_fertig)

    def _wlan_arbeit(self, ssid, passwort):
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
            waechter = wlan.Waechter(ssid, passwort, lambda art, inhalt: self.bote.senden(
                lambda: self._wlan_status(waechter, art, inhalt)))
            self.waechter = waechter
            waechter.start()
        return schnittstelle

    def _wlan_zurueck(self):
        waechter, self.waechter = self.waechter, None
        if waechter:
            waechter.stop()
        if self.wlan_geaendert:
            wlan.trennen(self.wlan_vorher)
            self.wlan_geaendert, self.wlan_vorher = False, None

    def _wlan_status(self, waechter, art, inhalt):
        if waechter is not self.waechter or self.schliesst:
            return
        if art in ("ok", "wiederverbunden"):
            self.wlan_text = ""
            if art == "wiederverbunden":
                self._kurz(inhalt or "WLAN wieder verbunden")
        else:
            self.wlan_text = inhalt or "Das WLAN des Endoskops ist weg."
            if art == "aufgegeben" and not self.bild_da:
                self.flaeche.setze(text=self.wlan_text + "\nDrücke Trennen und dann neu auf Verbinden.")
        self._status()

    def _wlan_fertig(self, schnittstelle, fehler):
        if self.schliesst:
            return
        if fehler is None:
            self._kamera_starten(schnittstelle)
            return
        self._setze_zustand("getrennt")
        grund = str(fehler).replace(wlan.VON_HAND, "").strip()
        inhalt = (f"{grund}\n\nDu kannst das WLAN auch in den Einstellungen deines Computers auswählen: "
                  f"Der Name beginnt beim KS Tools mit „{wlan.STANDARD_SSID}“, "
                  f"das Passwort ist {wlan.STANDARD_PASSWORT}.").strip()
        wahl = Dialog(self, "Das Verbinden hat nicht geklappt", inhalt,
                      (("Erneut versuchen", "haupt"), ("Ich habe das WLAN von Hand verbunden", None),
                       ("Anderes WLAN wählen", None), ("Abbrechen", "umriss")), figur="kein-signal").waehlen()
        if self.schliesst:
            return
        if wahl == 0:
            self.verbinden()
        elif wahl == 1:
            self._kamera_starten(None)
        elif wahl == 2:
            self._setze_zustand("verbindet")
            self.bote.hintergrund(wlan.netze, self._wlan_waehlen)

    def _wlan_waehlen(self, netze, _fehler):
        if self.schliesst:
            return
        self._setze_zustand("getrennt")
        dialog = WlanDialog(self, netze or [])
        if dialog.waehlen() == 0 and not self.schliesst:
            self._wlan_verbinden(dialog.name.text().strip(), dialog.passwort.text())

    def _kamera_starten(self, schnittstelle):
        self.kamera_nr += 1
        nummer = self.kamera_nr
        self.schnittstelle = schnittstelle
        self.jpeg = self.kamera_groesse = None
        self.letzte.clear()
        self.bild_da = False
        self.kamera_ok = True
        self.guete, self.takt = Signalguete(), Bildtakt()
        self._setze_zustand("verbunden")
        if not self.test:
            self.signal_uhr.start()
            self._signal_messen()
        self.flaeche.zeige(None, "Warte auf das Kamerabild …")
        klasse = kamera_modul.Testkamera if self.test else kamera_modul.Kamera
        try:
            self.kamera = klasse(lambda jpeg, zeit: self._neues_bild(nummer, jpeg, zeit),
                                 lambda art, inhalt: self.bote.senden(
                                     lambda: self._kamera_status(nummer, art, inhalt)),
                                 ip=self.ip, protokoll=self.protokoll, interface=schnittstelle)
            self.kamera.start()
        except Exception as fehler:
            self.trennen()
            self._fehler("Die Kamera lässt sich nicht starten", fehler)

    def _signal_messen(self):
        if self.zustand != "verbunden" or self.schliesst:
            self.signal_uhr.stop()
            return
        if self.signal_faden and self.signal_faden.is_alive():
            return
        nummer = self.kamera_nr

        def fertig(prozent, _fehler):
            if nummer == self.kamera_nr:
                self.guete.neu(prozent)
                self._status()
        schnittstelle = self.schnittstelle
        self.signal_faden = self.bote.hintergrund(lambda: wlan.signalstaerke(schnittstelle), fertig)

    def _kamera_status(self, nummer, art, inhalt):
        if nummer != self.kamera_nr or self.zustand != "verbunden" or self.schliesst:
            return
        self.kamera_ok = art == "verbunden"
        if not self.kamera_ok:
            self.bild_da = False
            rat = "" if art == "suche" else "\nIst das Endoskop an und in der Nähe?"
            self.flaeche.setze(text=(inhalt or "Suche das Endoskop …") + rat)
        elif self.griff is None and not self.test and RohTcp.titel in inhalt:
            self.griff = Griff(lambda taste: self.bote.senden(lambda: self._griff_taste(nummer, taste)),
                               ip=self.ip or kamera_modul.KAMERA_IP, interface=self.schnittstelle)
            self.griff.start()
        self._knoepfe()

    def _griff_taste(self, nummer, taste):
        if nummer == self.kamera_nr and self.isEnabled() and not QApplication.activeModalWidget():
            self.foto() if taste == "foto" else self.aufnahme_umschalten()

    def _kamera_abgeben(self):
        """-> Funktion, die Kamera und Griff im Hintergrund anhält; das Fenster kennt sie ab sofort nicht mehr."""
        laufend = [teil for teil in (self.griff, self.kamera) if teil]
        self.griff = self.kamera = None

        def anhalten():
            for teil in laufend:
                teil.stop()
        return anhalten

    def trennen(self):
        if self.zustand != "verbunden" or self.schliesst:
            return
        self.kamera_nr += 1
        self.bild_da = False
        self.wlan_text = ""
        self.aufnahme_stoppen()
        anhalten = self._kamera_abgeben()
        self._setze_zustand("trennt")

        def arbeit():
            anhalten()
            self._wlan_zurueck()
        self.bote.hintergrund(arbeit, self._getrennt)

    def _getrennt(self, _ergebnis, fehler):
        if self.schliesst:
            return
        self.jpeg = None
        self.flaeche.zeige()
        self._setze_zustand("getrennt")
        self._internet_pruefen()
        if fehler:
            self.wlan_geaendert = False
            self._fehler("Dein WLAN ist nicht zurückgekommen",
                         "Wähle es in den Netzwerkeinstellungen deines Computers aus.")

    def diagnose(self):
        from .diagnosefenster import DiagnoseFenster
        if self.aufnahme:
            self._fehler("Erst die Aufnahme stoppen", "Die Diagnose hält das Livebild an.")
            return
        # Das Endoskop bedient nur eine Verbindung, deshalb pausiert das Livebild.
        anhalten = self._kamera_abgeben()
        weiter = self.zustand == "verbunden"
        if weiter:
            self.kamera_nr += 1
            self.bild_da = False
            self.flaeche.zeige(None, "Die Diagnose läuft, das Livebild pausiert.")
            self._knoepfe()

        def oeffnen(*_):
            if self.schliesst:
                return
            fenster = DiagnoseFenster(self.ip, self.schnittstelle if weiter else None, self)
            fenster.exec()
            faden = fenster.faden
            fenster.deleteLater()
            if weiter and self.zustand == "verbunden" and not self.schliesst:
                self.bote.hintergrund(faden.join, lambda *_: self._nach_diagnose())
        self.bote.hintergrund(anhalten, oeffnen)

    def _nach_diagnose(self):
        if self.zustand == "verbunden" and not self.schliesst and self.kamera is None:
            self._kamera_starten(self.schnittstelle)

    # --- Foto und Video -------------------------------------------------

    def foto(self):
        jpeg = self.jpeg
        if self.seiten.currentIndex() != KAMERA or not self.bild_da or jpeg is None or self.schliesst:
            return
        lage, einstellungen = self._ausrichtung(), self.bildfeld.einstellungen
        jetzt, bilder = time.monotonic(), list(self.letzte)
        bilder = [b for zeit, b in bilder if jetzt - zeit < FOTO_SPANNE and b is not jpeg] + [jpeg]
        if not self.k_bestes.isChecked():
            bilder = []

        def arbeit():
            pfad = speichere_foto(jpeg, self.foto_ordner, *lage)
            # Das Original ist sicher, erst danach wird gerechnet; der Fotoknopf ist längst wieder frei.
            self.bote.senden(lambda: self._foto_fertig(pfad, None))
            with self._foto_sperre:
                try:
                    return self._foto_ableger(pfad, jpeg, bilder, einstellungen, lage)
                except Exception as fehler:
                    print(f"Foto verbessern: {fehler!r}")
                    raise NurOriginal("Nur das Original ist gespeichert") from fehler
        self.bote.hintergrund(arbeit, lambda pfad, fehler: self._foto_ableger_fertig(pfad, fehler))

    @staticmethod
    def _foto_ableger(original, jpeg, bilder, einstellungen, lage):
        verbessert = einstellungen != NEUTRAL
        if bilder:
            try:
                ergebnis = bestes_foto(bilder, einstellungen if verbessert else None)
                if verbessert or ergebnis.verwendet > 1 or bilder[ergebnis.schaerfster_index] is not jpeg:
                    return speichere_ableger(ergebnis.bild, original, "bestes-foto", *lage)
                return None            # das Original ist schon das beste
            except FotoFehler:
                pass
        if not verbessert:
            return None
        return speichere_ableger(Verbesserer(None).verarbeite(jpeg, einstellungen), original, "verbessert", *lage)

    def _foto_ableger_fertig(self, pfad, fehler):
        if self.schliesst:
            return
        if isinstance(fehler, NurOriginal):
            self._kurz(str(fehler))
        elif fehler:
            self._foto_fertig(None, fehler)
        elif pfad and self.seiten.currentIndex() == GALERIE and self.galerie.stapel.currentIndex() == 0:
            self.galerie.neu_laden()

    def _foto_fertig(self, _pfad, fehler):
        if fehler:
            self._fehler("Das Foto wurde nicht gespeichert", fehler)
        else:
            self._kurz("Foto gespeichert")

    def aufnahme_umschalten(self):
        if self.aufnahme:
            self.aufnahme_stoppen()
        elif self.bild_da and not self.schliesst and self.seiten.currentIndex() == KAMERA:
            try:
                aufnahme = Aufnahme(self.video_ordner, lambda a: self.bote.senden(
                    lambda: self._aufnahme_fertig(a)))
            except AufnahmeFehler as fehler:
                self._fehler("Die Aufnahme startet nicht", fehler)
                return
            self.aufnahmen_offen.append(aufnahme)
            if self.jpeg:
                aufnahme.bild(self.jpeg, self.drehung, self.gespiegelt)
            self.aufnahme = aufnahme
            self._knoepfe()

    def aufnahme_stoppen(self):
        if self.aufnahme:
            self.aufnahme.stopp()
            self.aufnahme = None
            self._kurz("Video wird gespeichert …")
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
            self._kurz_vorbei()
            self._fehler("Das Video wurde nicht richtig gespeichert", aufnahme.fehler)
            return
        self._kurz("Video gespeichert")
        if self.seiten.currentIndex() == GALERIE and self.galerie.stapel.currentIndex() == 0:
            self.galerie.neu_laden()
        if aufnahme.hinweis:
            self._fehler("Die Aufnahme ist beendet", aufnahme.hinweis + " Das Video bis dahin ist gespeichert.")

    def resizeEvent(self, ereignis):
        super().resizeEvent(ereignis)
        QTimer.singleShot(0, self, self._zoom_zeigen)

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
        self.galerie.werkbank.abbrechen()
        self.zeige_kamera()
        self.schliesst = True
        self.kamera_nr += 1
        self.kurz_text = self.wlan_text = ""
        self.bild_da = False
        self.flaeche.zeige(None, "Einen Moment, Aufnahmen werden gespeichert und dein WLAN kommt zurück …"
                           if self.wlan_geaendert else "Einen Moment …")
        self._knoepfe()
        anhalten = self._kamera_abgeben()
        offen, faeden = list(self.aufnahmen_offen), list(self.bote.faeden)

        def arbeit():
            probleme = []
            anhalten()
            # Kein Faden darf beim Programmende noch in OpenCV rechnen, das endet sonst mit einem Absturz.
            self._bild_schluss = True
            self._bild_neu.set()
            self._bild_faden.join()
            for aufnahme in offen:
                aufnahme.warten()
                if aufnahme.fehler:
                    probleme.append(aufnahme.fehler)
            for faden in faeden:       # laufender WLAN-Wechsel, Fotos
                faden.join()
            try:
                self._wlan_zurueck()
            except Exception:
                probleme.append("Dein WLAN ist nicht zurückgekommen. Wähle es in den "
                                "Netzwerkeinstellungen deines Computers aus.")
            return probleme
        self.bote.hintergrund(arbeit, self._beendet)

    def _beendet(self, probleme, fehler):
        probleme = (probleme or []) + ([str(fehler)] if fehler else [])
        if probleme:
            self._fehler("Beim Beenden ging etwas schief", "\n\n".join(probleme))
        self.fertig = True
        self.uhr.stop()
        self.close()


def starten(argumente):
    app = programm()
    fenster = Fenster(argumente.test, argumente.ip, argumente.protokoll)
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: fenster.close())
    fenster.show()
    if argumente.test:
        fenster.verbinden()
    return app.exec()
