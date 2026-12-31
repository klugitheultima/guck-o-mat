"""Videospieler ohne Ton. Liest selbst Bild für Bild statt über den Spieler des Betriebssystems:
Sprünge sind so auf allen Systemen bildgenau, und entladen() gibt die Datei sofort frei."""
import threading
import time

import cv2
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage


class _Lauf:
    """Eine geöffnete Datei. Alle Felder nur mit gehaltener Bedingung ändern."""

    def __init__(self, pfad):
        self.pfad = pfad
        self.bedingung = threading.Condition()
        self.ziel = 0.0                # gewünschter Sprung in Sekunden, nur der neueste zählt
        self.spielt = self.zu = False
        self.offen = False             # ein Bild ist unterwegs zur Oberfläche


class Spieler(QObject):
    bild = Signal(object, float)       # QImage, Sekunden im Video
    geoeffnet = Signal()               # dauer und bilddauer stehen fest
    zustand = Signal()                 # laeuft hat sich geändert
    am_ende = Signal()
    gescheitert = Signal(str)
    _post = Signal(object, str, object)

    def __init__(self, eltern):
        super().__init__(eltern)
        self._post.connect(self._empfangen, Qt.ConnectionType.QueuedConnection)
        self._lauf = self._faden = None
        self.laeuft = False
        self.dauer = self.stelle = 0.0
        self.bilddauer = 1 / 30

    def lade(self, pfad):
        self.entladen()
        self.dauer = self.stelle = 0.0
        self._lauf = _Lauf(pfad)
        self._faden = threading.Thread(target=self._arbeit, args=(self._lauf,), name="spieler", daemon=True)
        self._faden.start()

    def entladen(self):
        if self._lauf:
            with self._lauf.bedingung:
                self._lauf.zu = True
                self._lauf.bedingung.notify()
            self._faden.join(5)
        self._lauf = self._faden = None
        self._setze_laeuft(False)

    def start(self):
        if self._lauf:
            with self._lauf.bedingung:
                self._lauf.spielt = True
                self._lauf.bedingung.notify()
            self._setze_laeuft(True)

    def pause(self):
        if self._lauf:
            with self._lauf.bedingung:
                self._lauf.spielt = False
                self._lauf.bedingung.notify()
        self._setze_laeuft(False)

    def springe(self, sekunden):
        if self._lauf:
            with self._lauf.bedingung:
                self._lauf.ziel = sekunden
                self._lauf.bedingung.notify()

    def _setze_laeuft(self, an):
        if an != self.laeuft:
            self.laeuft = an
            self.zustand.emit()

    def _empfangen(self, lauf, art, inhalt):
        with lauf.bedingung:
            if art == "bild":
                lauf.offen = False
                lauf.bedingung.notify()
        if lauf is not self._lauf:
            return                     # Nachzügler einer schon geschlossenen Datei
        if art == "bild":
            fertig, self.stelle = inhalt
            self.bild.emit(fertig, self.stelle)
        elif art == "offen":
            self.dauer, self.bilddauer = inhalt
            self.geoeffnet.emit()
        elif art == "ende":
            if not lauf.spielt:        # sonst wurde inzwischen neu gestartet
                self._setze_laeuft(False)
                self.am_ende.emit()
        else:
            self._setze_laeuft(False)
            self.gescheitert.emit(inhalt)

    # --- im Lesefaden ---

    def _arbeit(self, lauf):
        film = None
        try:
            film = cv2.VideoCapture(lauf.pfad, cv2.CAP_FFMPEG)
            rate, anzahl = film.get(cv2.CAP_PROP_FPS), int(film.get(cv2.CAP_PROP_FRAME_COUNT))
            if not film.isOpened() or anzahl < 1 or not 0 < rate < 1000:
                raise ValueError("Die Datei enthält kein lesbares Video.")
            self._melden(lauf, "offen", (anzahl / rate, 1 / rate))
            self._abspielen(lauf, film, rate, anzahl)
        except Exception as fehler:
            self._melden(lauf, "fehler", str(fehler))
        finally:
            if film is not None:
                film.release()

    def _melden(self, lauf, art, inhalt):
        if not lauf.zu:
            self._post.emit(lauf, art, inhalt)

    def _abspielen(self, lauf, film, rate, anzahl):
        bei = -1                       # Nummer des zuletzt gelesenen Bildes
        takt = None                    # (Uhrzeit, Bildnummer), ab denen gerechnet wird
        while True:
            with lauf.bedingung:
                if not lauf.spielt:
                    takt = None
                    lauf.bedingung.wait_for(lambda: lauf.zu or lauf.spielt or lauf.ziel is not None)
                if lauf.zu:
                    return
                ziel, lauf.ziel = lauf.ziel, None
                if ziel is None and lauf.spielt:
                    if bei + 1 >= anzahl and takt is None:
                        ziel = 0.0     # stand am Ende: von vorn
                    elif bei + 1 >= anzahl:
                        lauf.spielt = False
                        self._post.emit(lauf, "ende", None)
                        continue
                    else:
                        takt = takt or (time.monotonic(), bei)
                        faellig = takt[0] + (bei + 1 - takt[1]) / rate
                        lauf.bedingung.wait_for(
                            lambda: lauf.zu or not lauf.spielt or lauf.ziel is not None,
                            max(0, faellig - time.monotonic()))
                        if lauf.zu or not lauf.spielt or lauf.ziel is not None:
                            continue
                elif ziel is None:
                    continue
            if ziel is not None:
                nummer = min(anzahl - 1, max(0, int(ziel * rate + 0.01)))
                bild = self._lesen(film, nummer, bei)
                if bild is None and nummer:      # Dateikopf nennt mehr Bilder, als da sind
                    anzahl = nummer
                    with lauf.bedingung:
                        if lauf.ziel is None:
                            lauf.ziel = (nummer - 1) / rate
                    bei = anzahl
                    continue
                if bild is None:
                    raise ValueError("Das Video enthält kein lesbares Bild.")
                bei, takt = nummer, None
            else:
                nummer = min(anzahl - 1, max(bei + 1, takt[1] + int((time.monotonic() - takt[0]) * rate)))
                bild = self._lesen(film, nummer, bei)
                if bild is None:
                    anzahl = bei + 1
                    continue
                bei = nummer
            hoehe, breite = bild.shape[:2]
            fertig = QImage(bild.data, breite, hoehe, bild.strides[0], QImage.Format.Format_BGR888).copy()
            with lauf.bedingung:
                # Nie mehr als ein Bild unterwegs, sonst staut es sich bei langsamer Oberfläche.
                lauf.bedingung.wait_for(lambda: lauf.zu or not lauf.offen)
                if lauf.zu:
                    return
                lauf.offen = True
            self._post.emit(lauf, "bild", (fertig, nummer / rate))

    @staticmethod
    def _lesen(film, nummer, bei):
        if not bei < nummer <= bei + 30:
            film.set(cv2.CAP_PROP_POS_FRAMES, nummer)
        else:
            for _ in range(nummer - bei - 1):
                if not film.grab():
                    return None
        ok, bild = film.read()
        return bild if ok else None
