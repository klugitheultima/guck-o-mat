"""Markierungen in Videos am Objekt halten. Ohne Qt, für einen Hintergrund-Thread gedacht.

Grundsatz: lieber keine Markierung als eine falsche. Der Bildfluss sagt nur voraus, wo die Stelle sein könnte.
Gezeigt wird sie erst, wenn der Vergleich mit einer gespeicherten Ansicht (Anker oder davon abgeleitet) stimmt.

Ablauf: Video in Graustufen lesen, Wiederholungen weglassen, örtlich normieren und Lichtreflexe ausblenden;
dann von jedem Anker vorwärts und rückwärts: Fluss -> Vorhersage -> Feinausrichtung an der Ansicht -> Prüfung.
Nach Verlust wird über SIFT-Merkmale neu gesucht. Zwischen zwei Ankern werden beide Richtungen vereinigt.
"""
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .aufnahme import OHNE_FENSTER, ffmpeg_pfad
from .bildverbesserung import Abgebrochen, pruefe_abbruch      # noqa: F401  Abgebrochen auch für Aufrufer
from .markierungen import (MAX_MARKIERUNGEN, Lage, MarkierungsFehler, beidatei, mitte, schreibe_json, umriss)

RECHENGROESSE = 800          # längere Bildseite beim Rechnen
BLENDE = 0.15                # Sekunden zum Ein- und Ausblenden, innerhalb der gesicherten Zeit
LUECKE = 0.6                 # so lange darf der Fluss allein überbrücken, wenn er danach bestätigt wird
KURZ = 3                     # kürzere Fundstücke gelten als Zufall
VERSION = 1


class VerfolgungsFehler(MarkierungsFehler):
    """Verständliche deutsche Meldung für den Benutzer."""


# --- Ähnlichkeitsabbildungen als 2×3-Matrix ---

EINS = np.array([[1.0, 0, 0], [0, 1.0, 0]])


def _nach(a, b):
    """Erst b, dann a."""
    return np.column_stack([a[:, :2] @ b[:, :2], a[:, :2] @ b[:, 2] + a[:, 2]])


def _umkehr(a):
    return cv2.invertAffineTransform(a)


def _auf(a, p):
    return p @ a[:, :2].T + a[:, 2]


def _skala(a):
    return math.hypot(a[0, 0], a[1, 0])


def _winkel(a):
    return math.atan2(a[1, 0], a[0, 0])


def _schaetze(von, nach, schwelle=2.0, mindest=6):
    """Robuste Ähnlichkeit -> (Matrix, Treffermaske) oder (None, None)"""
    if len(von) < mindest:
        return None, None
    m, treffer = cv2.estimateAffinePartial2D(von.astype(np.float32), nach.astype(np.float32), method=cv2.RANSAC,
                                             ransacReprojThreshold=schwelle, maxIters=400, confidence=0.995)
    if m is None or not np.isfinite(m).all() or not 0.2 < _skala(m) < 5:
        return None, None
    return m, treffer.ravel().astype(bool)


# --- Bilder ---

class _Bild:
    """Örtlich normiertes Bild ohne Lichtreflexe, dazu bei Bedarf Merkmale."""

    def __init__(self, grau):
        self.grau = grau
        reflex = cv2.dilate((grau >= 236).astype(np.uint8), np.ones((9, 9), np.uint8))
        self.gueltig = 1 - reflex
        w = self.gueltig.astype(np.float32)
        f = cv2.GaussianBlur(grau, (0, 0), 1.0).astype(np.float32)
        gewicht = cv2.blur(w, (31, 31)) + 1e-3
        mittel = cv2.blur(f * w, (31, 31)) / gewicht
        ab = (f - mittel) * w
        streu = np.sqrt(np.maximum(cv2.blur(ab * ab, (31, 31)), 0) / gewicht)      # Rundung kann < 0 ergeben
        self.norm = np.clip(ab / (streu + 3.0), -2.8, 2.8)
        self.acht = cv2.convertScaleAbs(self.norm, alpha=45, beta=128)
        self._stufen = [(self.norm, w)]
        self._sperre = threading.Lock()
        self._merkmale = None

    def stufe(self, n):
        with self._sperre:
            while len(self._stufen) <= n:
                a, w = self._stufen[-1]
                halb = (a.shape[1] // 2, a.shape[0] // 2)
                self._stufen.append((cv2.resize(a, halb, interpolation=cv2.INTER_AREA),
                                     cv2.resize(w, halb, interpolation=cv2.INTER_AREA)))
            return self._stufen[n]

    def merkmale(self):
        """SIFT-Punkte und Beschreibungen"""
        with self._sperre:
            if self._merkmale is None:
                punkte, besch = cv2.SIFT_create(900, contrastThreshold=0.03).detectAndCompute(self.acht, self.gueltig)
                orte = np.array([p.pt for p in punkte], np.float64).reshape(-1, 2)
                self._merkmale = orte, (besch if besch is not None else np.zeros((0, 128), np.float32))
            return self._merkmale

    def ecken(self, anzahl, maske=None, abstand=7):
        maske = self.gueltig if maske is None else maske & self.gueltig
        p = cv2.goodFeaturesToTrack(self.acht, anzahl, 0.02, abstand, mask=maske, blockSize=5)
        return np.zeros((0, 2), np.float32) if p is None else p.reshape(-1, 2)


def _verschieden(a, b):
    unterschied = cv2.resize(cv2.absdiff(a, b).astype(np.float32), (max(1, a.shape[1] // 16), max(1, a.shape[0] // 16)),
                             interpolation=cv2.INTER_AREA)
    return unterschied.max() > 4 or unterschied.mean() > 0.25


class _Film:
    """Alle verschiedenen Bilder des Videos, platzsparend in einer Zwischendatei."""

    def __init__(self, pfad, melden):
        ffmpeg = ffmpeg_pfad()
        if not ffmpeg:
            raise VerfolgungsFehler("Zum Verfolgen fehlt das Programm ffmpeg.")
        if not os.path.isfile(pfad):
            raise VerfolgungsFehler("Das Video wurde nicht gefunden.")
        self._datei = tempfile.TemporaryFile()
        self._orte, self.zeiten = [], []
        self._sperre = threading.Lock()
        self._bilder, self._fluesse = OrderedDict(), {}
        try:
            self._lesen(ffmpeg, pfad, melden)
        except BaseException:
            self._datei.close()
            raise

    def _lesen(self, ffmpeg, pfad, melden):
        kopf = subprocess.run([ffmpeg, "-hide_banner", "-i", "file:" + pfad], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=OHNE_FENSTER).stderr
        rate = re.search(rb"([\d.]+) fps", kopf)
        self.rate = min(30.0, float(rate[1])) if rate and float(rate[1]) > 0 else 30.0
        laenge = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", kopf)
        dauer = int(laenge[1]) * 3600 + int(laenge[2]) * 60 + float(laenge[3]) if laenge else 0
        g = RECHENGROESSE
        lauf = subprocess.Popen(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "file:" + pfad, "-an", "-vf",
             f"fps={self.rate},scale='if(gte(iw,ih),min({g},iw),-2)':'if(gte(iw,ih),-2,min({g},ih))'",
             "-pix_fmt", "gray", "-c:v", "pgm", "-f", "image2pipe", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=1 << 20,
            creationflags=OHNE_FENSTER)
        nummer, letztes = 0, None
        try:
            while lauf.stdout.readline().strip() == b"P5":
                breite, hoehe = map(int, lauf.stdout.readline().split())
                lauf.stdout.readline()
                roh = lauf.stdout.read(breite * hoehe)
                if len(roh) < breite * hoehe:
                    break
                grau = np.frombuffer(roh, np.uint8).reshape(hoehe, breite)
                # Aufnahmen haben feste 30 Bilder/s, die Kamera liefert weniger: Wiederholungen auslassen.
                # Verglichen wird mit dem letzten behaltenen Bild, so geht auch langsame Bewegung nicht verloren.
                if letztes is None or _verschieden(grau, letztes):
                    letztes = grau
                    daten = cv2.imencode(".jpg", grau, [cv2.IMWRITE_JPEG_QUALITY, 96])[1].tobytes()
                    self._orte.append((self._datei.tell(), len(daten)))
                    self._datei.write(daten)
                    self.zeiten.append(nummer / self.rate)
                nummer += 1
                if nummer % 10 == 0:
                    melden(min(1.0, nummer / self.rate / dauer) if dauer else 0.0)
        finally:
            lauf.stdout.close()
            if lauf.poll() is None:
                try:
                    lauf.wait(2)
                except subprocess.TimeoutExpired:
                    lauf.kill()
                    lauf.wait()
        if not self._orte:
            raise VerfolgungsFehler("Das Video lässt sich nicht lesen.")
        self.groesse = letztes.shape[1], letztes.shape[0]
        self.ende = nummer / self.rate

    def __len__(self):
        return len(self._orte)

    def index(self, zeit):
        return max(0, int(np.searchsorted(self.zeiten, zeit + 0.005, "right")) - 1)

    def bild(self, i):
        with self._sperre:
            if i in self._bilder:
                self._bilder.move_to_end(i)
                return self._bilder[i]
            self._datei.seek(self._orte[i][0])
            daten = self._datei.read(self._orte[i][1])
        bild = _Bild(cv2.imdecode(np.frombuffer(daten, np.uint8), cv2.IMREAD_GRAYSCALE))
        with self._sperre:
            bild = self._bilder.setdefault(i, bild)
            while len(self._bilder) > 24:
                self._bilder.popitem(last=False)
        return bild

    def fluss(self, i):
        """Geprüfte Punktpaare von Bild i nach i+1, gilt umgekehrt auch rückwärts."""
        with self._sperre:
            if i in self._fluesse:
                return self._fluesse[i]
        a, b = self.bild(i), self.bild(i + 1)
        p = a.ecken(600)
        paare = _punktfluss(a.acht, b.acht, p, 21, 4, 1.0) if len(p) else None
        paare = (p, p) if paare is None else (p[paare[1]], paare[0][paare[1]])
        with self._sperre:
            self._fluesse[i] = paare
        return paare

    def schliessen(self):
        self._datei.close()


def _punktfluss(a, b, p, fenster, stufen, grenze):
    """Lucas-Kanade mit Gegenprobe -> (Ziele, gut?)"""
    wahl = dict(winSize=(fenster, fenster), maxLevel=stufen,
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.02))
    p = p.astype(np.float32).reshape(-1, 1, 2)
    q, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, **wahl)
    if q is None:
        return None
    r, ok2, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, **wahl)
    gut = (ok.ravel() > 0) & (ok2.ravel() > 0) & (np.hypot(*(p - r).reshape(-1, 2).T) < grenze)
    return q.reshape(-1, 2), gut


# --- Ansichten: so sah die Stelle in einem gesicherten Bild aus ---

class _Ansicht:
    def __init__(self, bild, lage, form, stufe):
        """lage: Ankerbild -> dieses Bild; form: Umriss im Ankerbild"""
        self.bild, self.lage, self.stufe = bild, lage, stufe
        hoch, breit = bild.acht.shape
        self.form = _auf(lage, form)
        innen = np.zeros((hoch, breit), np.uint8)
        cv2.fillPoly(innen, [np.round(self.form).astype(np.int32)], 1)
        innen = cv2.dilate(innen, np.ones((5, 5), np.uint8))
        masse = float(np.ptp(self.form, axis=0).max())
        fein = max(breit, hoch) / 640
        saum = min(max(0.45 * masse, 26 * fein), 60 * fein)
        abstand = cv2.distanceTransform(1 - innen, cv2.DIST_L2, 3)
        self.innen, self.umfeld = innen, (abstand <= saum).astype(np.uint8)
        self.weit = (abstand <= max(masse, 70 * fein)).astype(np.uint8)
        self.punkte = bild.ecken(90, self.umfeld, 5)
        self.punkt_innen = self._in(innen, self.punkte)
        self._merkmale = None

        # Vergleichsraster: höchstens etwa 72 Schritte breit
        ys, xs = np.nonzero(self.umfeld)
        self.leer = len(xs) < 50
        if self.leer:
            return
        x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        self.schritt = max(1.5, max(x1 - x0, y1 - y0) / 72)
        n = (max(4, int((x1 - x0) / self.schritt)), max(4, int((y1 - y0) / self.schritt)))
        self.raster, self.anfang = n, (x0, y0)
        t, w = self._abtasten(bild, EINS, 0)
        s = self.schritt
        orte = np.stack(np.meshgrid(np.arange(n[0]), np.arange(n[1])), -1).reshape(-1, 2) * s + (x0, y0)
        self.m_umfeld = self._in(self.umfeld, orte).reshape(n[1], n[0]).astype(np.float32) * (w > 0.6)
        self.m_innen = self._in(innen, orte).reshape(n[1], n[0]).astype(np.float32) * (w > 0.6)
        self.innen_blind = self.m_innen.sum() < 0.3 * self._in(innen, orte).sum()
        self.muster = t

    @staticmethod
    def _in(maske, p):
        q = np.round(p).astype(int)
        drin = (q[:, 0] >= 0) & (q[:, 1] >= 0) & (q[:, 0] < maske.shape[1]) & (q[:, 1] < maske.shape[0])
        aus = np.zeros(len(p), bool)
        aus[drin] = maske[q[drin, 1], q[drin, 0]] > 0
        return aus

    def _abtasten(self, bild, rel, rand):
        """Tastet bild im Raster dieser Ansicht ab; rel: Ansicht -> bild."""
        s = self.schritt
        stufe = min(2, max(0, int(round(math.log2(max(1.0, s * _skala(rel)))))))
        norm, gueltig = bild.stufe(stufe)
        raster = np.array([[s, 0, self.anfang[0] - rand * s], [0, s, self.anfang[1] - rand * s]], float)
        f = 1 / 2 ** stufe
        a = _nach(np.array([[f, 0, (f - 1) / 2], [0, f, (f - 1) / 2]]), _nach(rel, raster))
        g = (self.raster[0] + 2 * rand, self.raster[1] + 2 * rand)
        return tuple(cv2.warpAffine(q, a, g, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP) for q in (norm, gueltig))

    def merkmale(self):
        if self._merkmale is None:
            orte, besch = self.bild.merkmale()
            drin = self._in(self.weit, orte)
            self._merkmale = orte[drin], besch[drin]
        return self._merkmale

    def pruefen(self, bild, rel, nur_innen=False):
        """-> (Güte innen, Güte Umfeld, eindeutig?, Verschiebung zur besten Stelle in Punkten dieser Ansicht)

        Die Verschiebeprobe entlarvt Stellen, die an mehreren Orten gleich gut passen (glatte Fläche,
        gerade Kante, regelmäßiges Muster)."""
        rand = 9
        c, w = self._abtasten(bild, rel, rand)
        w = (w > 0.6).astype(np.float32)
        c = c * w
        mu = self.m_innen if nur_innen else self.m_umfeld
        t = self.muster * mu
        zaehler = cv2.matchTemplate(c, t, cv2.TM_CCORR)
        n1 = cv2.matchTemplate(w, t * t, cv2.TM_CCORR)
        n2 = cv2.matchTemplate(c * c, mu, cv2.TM_CCORR)
        feld = zaehler / np.sqrt(np.maximum(n1 * n2, 1e-3))
        guete = float(feld[rand, rand])
        deckung = float((w[rand:-rand, rand:-rand] * mu).sum() / max(1.0, mu.sum()))
        cm, wm = c[rand:-rand, rand:-rand], w[rand:-rand, rand:-rand] * self.m_innen
        flaeche = float(wm.sum())
        if flaeche < 0.5 * float(self.m_innen.sum()) or deckung < 0.4:
            return 0.0, 0.0, False, (0.0, 0.0)
        flaeche = max(flaeche, 1.0)
        et, ec = float((self.muster ** 2 * wm).sum()), float((cm ** 2 * wm).sum())
        innen = float((self.muster * cm * wm).sum()) / math.sqrt(max(et * ec, 1e-6))
        if self.innen_blind or max(et, ec) / flaeche < 0.2:
            innen = guete                     # innen glatt oder überstrahlt: nur das Umfeld sagt etwas aus
        _, spitze, _, (sx, sy) = cv2.minMaxLoc(feld)
        yy, xx = np.ogrid[-rand:rand + 1, -rand:rand + 1]
        # Abstand 4 Rasterschritte: dort muss die Übereinstimmung klar schlechter sein.
        fern = float(feld[(xx * xx + yy * yy) >= 20].max())
        dx, dy = float(sx - rand), float(sy - rand)
        if 0 < sx < 2 * rand and 0 < sy < 2 * rand:       # Parabel für Bruchteile
            for achse, (l, r) in enumerate(((feld[sy, sx - 1], feld[sy, sx + 1]), (feld[sy - 1, sx], feld[sy + 1, sx]))):
                nenner = l - 2 * spitze + r
                if nenner < -1e-6:
                    d = 0.5 * (l - r) / nenner
                    dx, dy = (dx + d, dy) if achse == 0 else (dx, dy + d)
        dx, dy = dx * self.schritt, dy * self.schritt
        genau = math.hypot(dx, dy) <= 4 * max(1.0, max(self.innen.shape) / 640)
        return innen, guete, fern < guete - 0.12 and fern < 0.86 * guete and genau, (dx, dy)

    def verwechselbar(self):
        """Größte Ähnlichkeit (0..1) mit einer anderen Stelle im selben Bild: Gitter, Rillen, gerade Kanten."""
        hoch, breit = self.bild.acht.shape
        rand = int(max(hoch, breit) / self.schritt)
        c, w = self._abtasten(self.bild, EINS, rand)
        x0, y0 = (max(0, int(rand - a / self.schritt)) for a in self.anfang)
        x1, y1 = (int(rand + (g - a) / self.schritt) for g, a in zip((breit, hoch), self.anfang))
        c, w = c[y0:y1 + 1, x0:x1 + 1], (w[y0:y1 + 1, x0:x1 + 1] > 0.6).astype(np.float32)
        if c.shape[0] < self.raster[1] or c.shape[1] < self.raster[0]:
            return 0.0                        # Stelle füllt das ganze Bild
        c, mu = c * w, self.m_umfeld
        t = self.muster * mu
        gemeinsam = cv2.matchTemplate(w, mu, cv2.TM_CCORR)
        nenner = cv2.matchTemplate(w, t * t, cv2.TM_CCORR) * cv2.matchTemplate(c * c, mu, cv2.TM_CCORR)
        feld = cv2.matchTemplate(c, t, cv2.TM_CCORR) / np.sqrt(np.maximum(nenner, 1.0))
        yy, xx = np.ogrid[:feld.shape[0], :feld.shape[1]]
        fern = ((xx - (rand - x0)) ** 2 + (yy - (rand - y0)) ** 2 >= 20) & (gemeinsam > 0.6 * mu.sum())
        return float(feld[fern].max()) if fern.any() else 0.0

    def ueberall_gleich(self, bild, rel):
        """Stimmt auch jeder Teil für sich? Sonst schiebt sich etwas davor, und die Ansicht darf nicht
        als Vorlage dienen: Die Markierung würde sonst auf das Hindernis übergehen."""
        c, w = self._abtasten(bild, rel, 0)
        w = (w > 0.6) * self.m_umfeld
        n = max(8, max(self.raster) // 4)
        for y in range(0, self.raster[1] - n // 2, n):
            for x in range(0, self.raster[0] - n // 2, n):
                q = np.s_[y:y + n, x:x + n]
                if w[q].sum() < 0.35 * n * n:
                    continue
                et, ec = float((self.muster[q] ** 2 * w[q]).sum()), float((c[q] ** 2 * w[q]).sum())
                if max(et, ec) / w[q].sum() > 0.2 and (self.muster[q] * c[q] * w[q]).sum() < 0.35 * math.sqrt(et * ec):
                    return False
        return True

    def ausrichten(self, bild, rel):
        """Feinausrichtung ab der Vorhersage rel -> (Matrix, Zahl der Treffer) oder (None, 0)"""
        hoch, breit = bild.acht.shape
        treffer = 0
        for runde in range(2):
            ziel = _auf(rel, self.punkte.astype(float))
            r = 14
            drin = ((ziel > r).all(1) & (ziel[:, 0] < breit - r) & (ziel[:, 1] < hoch - r)
                    & (self.punkte > r / 2).all(1)
                    & (self.punkte < np.array(self.innen.shape[::-1]) - r / 2).all(1))
            if drin.sum() < 6:
                return None, 0
            ziel, innen = ziel[drin], self.punkt_innen[drin]
            x0, y0 = np.maximum(0, np.floor(ziel.min(0)) - 40).astype(int)
            x1, y1 = np.minimum((breit, hoch), np.ceil(ziel.max(0)) + 40).astype(int)
            versatz = rel.copy()
            versatz[:, 2] -= (x0, y0)
            soll = cv2.warpAffine(self.bild.acht, versatz, (int(x1 - x0), int(y1 - y0)), flags=cv2.INTER_LINEAR,
                                  borderMode=cv2.BORDER_CONSTANT, borderValue=128)
            paar = _punktfluss(soll, np.ascontiguousarray(bild.acht[y0:y1, x0:x1]), ziel - (x0, y0), 19, 2, 0.8)
            if paar is None:
                return None, 0
            q, gut = paar[0].astype(float) + (x0, y0), paar[1]
            m, ok = self._vereinen(ziel[gut], q[gut], innen[gut])
            if m is None or ok < 0.35 * len(ziel) and ok < 14:
                return None, 0
            rel, treffer = _nach(m, rel), ok
            if np.hypot(*(_auf(m, ziel) - ziel).T).max() < 1.5:
                break
        return rel, treffer

    @staticmethod
    def _vereinen(p, q, innen):
        """Das Umfeld hilft, solange es sich mit dem Inneren bewegt; sonst zählt nur das Innere."""
        m, ok = _schaetze(p, q)
        if innen.sum() >= 6 and (m is None or ok[innen].mean() < 0.6):
            m, ok = _schaetze(p[innen], q[innen])
        return (None, 0) if m is None else (m, int(ok.sum()))


# --- Ein Lauf von einem Anker in eine Richtung ---

class _Lauf:
    def __init__(self, film, start, ende, form):
        self.film, self.i, self.ende = film, start, ende
        self.richtung = 1 if ende >= start else -1
        self.form = form
        self.mitte = (form.min(0) + form.max(0)) / 2
        self.ansichten = [_Ansicht(film.bild(start), EINS, form, 0)]
        self.lage, self.blind, self.folge, self.seit = EINS, 0, 99, 0
        self.stand = {start: (EINS, 1.0)}       # Bild -> (Lage, Sicherheit)
        self.verkleinert = False
        self.offen = []                          # vom Fluss vermutete, noch unbestätigte Lagen
        self.brauchbar = (not self.ansichten[0].leer and self.im_bild(EINS)
                          and self.ansichten[0].verwechselbar() < 0.8)

    def im_bild(self, lage):
        x, y = _auf(lage, self.mitte[None])[0]
        return 0 <= x < self.film.groesse[0] and 0 <= y < self.film.groesse[1]

    def schritt(self):
        """Ein Bild weiter. False, wenn fertig."""
        if not self.brauchbar or self.i == self.ende:
            return False
        alt, self.i = self.i, self.i + self.richtung
        bild = self.film.bild(self.i)
        self.seit += 1
        vorher = self._vorhersage(alt) if self.lage is not None else None
        fund = self._bestaetigen(bild, vorher) if vorher is not None else None
        if fund is None and (self.lage is None or vorher is None or self.blind >= 2) and self.i % 2 == 0:
            fund = self._suchen(bild)
            if fund:
                self.folge = 0
                self.offen = []
        if fund:
            lage, sicher, treffer = fund
            self._luecke(vorher, lage)
            self.lage, self.blind = lage, 0
            self.folge += 1
            self.stand[self.i] = (lage, sicher)
            self._merken(bild, lage, sicher, treffer)
            return True
        self.folge = 0
        self.blind += 1
        if vorher is None or self.blind > 40 or not self.im_bild(vorher):
            self.lage, self.offen = None, []
        else:
            self.lage = vorher
            self.offen.append((self.i, vorher))
        return True

    def _vorhersage(self, alt):
        a, b = self.film.fluss(min(alt, self.i))
        if self.richtung < 0:
            a, b = b, a
        if len(a) < 6:
            return None
        nahe = _Ansicht._in(self.ansichten[0].umfeld, _auf(_umkehr(self.lage), a.astype(float)))
        m = None
        if nahe.sum() >= 8:
            m, ok = _schaetze(a[nahe], b[nahe], 2.5)
            if m is not None and ok.mean() < 0.4:
                m = None
        if m is None:                            # örtlich zu wenig Halt: Bewegung der Umgebung
            ort = _auf(self.lage, self.mitte[None])[0]
            naechste = np.argsort(((a - ort) ** 2).sum(1))[:80]
            m, ok = _schaetze(a[naechste], b[naechste], 3.0)
            if m is None or ok.mean() < 0.4:
                return None
        neu = _nach(m, self.lage)
        return neu if 0.15 < _skala(neu) < 7 else None

    def _reihenfolge(self, lage):
        def fremd(a):
            rel = _nach(lage, _umkehr(a.lage))
            return 2 * abs(math.log(_skala(rel))) + abs(_winkel(rel)) / 0.6 + 0.12 * a.stufe
        return sorted(self.ansichten, key=fremd)

    def _bestaetigen(self, bild, lage, streng=False, ansichten=None):
        if not self.im_bild(lage):
            return None
        for ansicht in ansichten or self._reihenfolge(lage)[:3]:
            rel = _nach(lage, _umkehr(ansicht.lage))
            neu, treffer = ansicht.ausrichten(bild, rel)
            schwelle = 0.58 if streng else 0.5
            if neu is None:
                if streng:
                    continue
                # Zu wenige Einzelpunkte: nur bei sehr klarer Übereinstimmung der ganzen Fläche.
                innen, umfeld, klar, (dx, dy) = ansicht.pruefen(bild, rel)
                if not klar:
                    continue
                neu, schwelle = _nach(rel, np.array([[1.0, 0, dx], [0, 1.0, dy]])), 0.7
            innen, umfeld, klar, _ = ansicht.pruefen(bild, neu)
            if (not klar or umfeld < schwelle) and not streng and innen >= 0.6 and not ansicht.innen_blind \
                    and ansicht.m_innen.sum() >= 150:
                # Hintergrund wandert anders als das Objekt davor: Dann muss das Innere allein eindeutig sein.
                innen, umfeld, klar, _ = ansicht.pruefen(bild, neu, True)
            if klar and umfeld >= schwelle and innen >= schwelle:
                ganz = _nach(neu, ansicht.lage)
                if self.im_bild(ganz):
                    return ganz, min(1.0, 0.5 * (innen + umfeld)), treffer
        return None

    def _suchen(self, bild):
        """Neu finden über Merkmale, streng geprüft."""
        orte, besch = bild.merkmale()
        if len(orte) < 8:
            return None
        if not self.verkleinert:
            # Halb so große Fassung des Ankers, damit die Stelle auch aus größerer Entfernung wiederkommt.
            self.verkleinert = True
            grau = self.ansichten[0].bild.grau
            klein = cv2.resize(grau, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            ansicht = _Ansicht(_Bild(klein), np.array([[0.5, 0, -0.25], [0, 0.5, -0.25]]), self.form, 0.5)
            if not ansicht.leer:
                self.ansichten.insert(1, ansicht)
        auswahl = self.ansichten[:2] + self.ansichten[2:][::-max(1, len(self.ansichten) // 4)][:4]
        for ansicht in auswahl:
            p, b = ansicht.merkmale()
            if len(p) < 8:
                continue
            paare = cv2.BFMatcher(cv2.NORM_L2).knnMatch(b, besch, 2)
            paare = [k[0] for k in paare if len(k) == 2 and k[0].distance < 0.78 * k[1].distance]
            if len(paare) < 8:
                continue
            m, ok = _schaetze(p[[k.queryIdx for k in paare]], orte[[k.trainIdx for k in paare]], 4.0, 8)
            if m is None or ok.sum() < 8 or not 0.25 < _skala(m) < 4:
                continue
            fund = self._bestaetigen(bild, _nach(m, ansicht.lage), True, [ansicht])
            if fund:
                return fund
        return None

    def _luecke(self, vorher, lage):
        """Der Fluss kam dort an, wo die Ansicht bestätigt: dann stimmte auch der Weg dazwischen."""
        offen, self.offen = self.offen, []
        zeit = self.film.zeiten
        if not offen or vorher is None or abs(zeit[self.i] - zeit[offen[0][0]]) > LUECKE:
            return
        fehler = _auf(lage, self.mitte[None])[0] - _auf(vorher, self.mitte[None])[0]
        fein = max(self.film.groesse) / 640
        if np.hypot(*fehler) > 4 * fein or abs(math.log(_skala(lage) / _skala(vorher))) > 0.08:
            return
        for k, (i, m) in enumerate(offen, 1):
            m = m.copy()
            m[:, 2] += fehler * k / (len(offen) + 1)
            if self.im_bild(m):
                self.stand[i] = (m, 0.4)

    def _merken(self, bild, lage, sicher, treffer):
        """Neue Ansicht, wenn sich die Stelle merklich verändert hat und die Lage gut gesichert ist."""
        if self.folge < 5 or self.seit < 4 or sicher < 0.62 or treffer < 12 or len(self.ansichten) >= 40:
            return
        ecken = _auf(lage, self.form)
        if (ecken < 4).any() or (ecken > np.array(self.film.groesse) - 4).any():
            return
        naechste = self._reihenfolge(lage)[0]
        rel = _nach(lage, _umkehr(naechste.lage))
        if abs(math.log(_skala(rel))) > 0.22 or abs(_winkel(rel)) > 0.4 or sicher < 0.75:
            if not naechste.ueberall_gleich(bild, rel):
                return
            neu = _Ansicht(bild, lage, self.form, naechste.stufe + 1)
            if not neu.leer and len(neu.punkte) >= 12:
                neu.merkmale()
                self.ansichten.append(neu)
                self.seit = 0

    def ergebnis(self, start):
        """{Bild: (Lage, Sicherheit)}, ohne vereinzelte Zufallsfunde"""
        aus, stueck = {}, []
        for i in sorted(self.stand) + [None]:
            if stueck and (i is None or i != stueck[-1] + 1):
                if len(stueck) >= KURZ or start in stueck:
                    aus.update((j, self.stand[j]) for j in stueck)
                stueck = []
            if i is not None:
                stueck.append(i)
        return aus


# --- Ergebnis ---

def _kennung(m):
    """Ändert sich, sobald neu verfolgt werden muss; Text, Farbe und Zeitbereich zählen nicht."""
    werte = [m.art, [[round(a.zeit, 3), [[round(float(v), 5) for v in p] for p in a.punkte]] for a in m.alle_anker()]]
    return hashlib.sha1(json.dumps(werte).encode()).hexdigest()[:16]


class Spuren:
    """Lagen aller Markierungen über die Zeit. Jede Spur ist ein Feld Bild × (sichtbar, x, y, Skala,
    Drehung in Grad, Sicherheit); zeiten sind die Anfangszeiten der verschiedenen Videobilder."""

    def __init__(self, zeiten, ende, bereiche=None):
        self.zeiten = np.asarray(zeiten, float)
        self.ende = float(ende)
        self.spuren, self.kennungen = {}, {}
        self.bereiche = bereiche or {}           # id -> (von, bis)

    def _setzen(self, m, feld):
        self.spuren[m.id], self.kennungen[m.id] = feld, _kennung(m)
        self.bereiche[m.id] = (m.von, m.bis)

    def aktuell(self, markierung):
        """False: Markierung ist neu oder wurde seit dem Verfolgen verschoben."""
        return self.kennungen.get(markierung.id) == _kennung(markierung)

    def sichtbarer_anteil(self, id_):
        """0..1; nahe 0 heißt: Die Stelle ließ sich nicht verfolgen."""
        feld = self.spuren.get(id_)
        if feld is None:
            return 0.0
        return float((feld[:, 0] * np.diff(np.append(self.zeiten, self.ende))).sum() / max(self.ende, 1e-6))

    def bereiche_sichtbar(self, id_):
        """[(von, bis)] in Sekunden, etwa für die Zeitleiste"""
        feld = self.spuren.get(id_)
        if feld is None:
            return []
        grenzen = np.flatnonzero(np.diff(np.concatenate([[0], feld[:, 0] > 0.5, [0]]).astype(int)))
        zeiten = np.append(self.zeiten, self.ende)
        return [(float(zeiten[a]), float(zeiten[b])) for a, b in grenzen.reshape(-1, 2)]

    def lagen(self, zeit, markierungen=None):
        """{id: Lage} für zeichnen(). Mit markierungen gelten deren aktuelle Zeitbereiche, und seit dem
        Verfolgen verschobene oder neue erscheinen nur genau dort, wo der Benutzer sie gesetzt hat."""
        zeit = float(zeit)
        i = max(0, int(np.searchsorted(self.zeiten, zeit + 0.005, "right")) - 1)
        aus = {}
        for id_, feld in self.spuren.items():
            aus[id_] = self._lage(id_, feld, i, zeit)
        if markierungen is None:
            for id_, (von, bis) in self.bereiche.items():
                if (von is not None and zeit < von) or (bis is not None and zeit > bis):
                    aus[id_] = Lage(0.5, 0.5, sicherheit=0.0, sichtbar=False, deckkraft=0.0)
            return aus
        gefiltert = {}
        for m in markierungen:
            if not m.im_bereich(zeit):
                continue
            if self.aktuell(m):
                gefiltert[m.id] = aus[m.id]
                continue
            for a in m.alle_anker():
                if abs(a.zeit - zeit) <= 0.05:
                    gefiltert[m.id] = _grundlage(m, a)
        return gefiltert

    def _lage(self, id_, feld, i, zeit):
        if not len(feld) or feld[i, 0] < 0.5 or zeit > self.ende + 0.05:
            return Lage(0.5, 0.5, sicherheit=0.0, sichtbar=False, deckkraft=0.0)
        deck = 1.0
        for von, bis in self.bereiche_sichtbar(id_):
            if von <= self.zeiten[i] < bis:
                if von > self.zeiten[0]:
                    deck = min(deck, (zeit - von + 1 / 30) / BLENDE)
                if bis < self.ende - 1e-6:
                    deck = min(deck, (bis - zeit) / BLENDE)
        _, x, y, skala, drehung, sicher = map(float, feld[i])
        return Lage(x, y, skala, drehung, sicher, True, min(1.0, max(0.0, deck)))

    def speichern(self, mediendatei):
        """Eigene Datei neben der Beidatei: groß, aber jederzeit neu berechenbar."""
        stellen = (0, 5, 5, 4, 2, 2)
        spuren = {}
        for id_, feld in self.spuren.items():
            spuren[id_] = {"kennung": self.kennungen[id_], "bereich": list(self.bereiche.get(id_, (None, None))),
                           "werte": [[round(float(v), s) for v, s in zip(z, stellen)] if z[0] > 0.5 else 0
                                     for z in feld]}
        schreibe_json(beidatei(mediendatei, ".spuren"), {
            "version": VERSION, "groesse": os.path.getsize(mediendatei), "ende": self.ende,
            "zeiten": [round(float(z), 4) for z in self.zeiten], "spuren": spuren})

    @staticmethod
    def laden(mediendatei):
        """Gespeicherte Spuren oder None (fehlt, beschädigt, gehört zu einem anderen Video)."""
        try:
            with open(beidatei(mediendatei, ".spuren"), encoding="utf-8") as datei:
                daten = json.load(datei)
            if daten["version"] != VERSION or daten["groesse"] != os.path.getsize(mediendatei):
                return None
            spuren = Spuren(daten["zeiten"], daten["ende"])
            if not len(spuren.zeiten) or not np.isfinite(spuren.zeiten).all() or (np.diff(spuren.zeiten) <= 0).any():
                return None
            for id_, e in daten["spuren"].items():
                feld = np.array([z if z else [0.0] * 6 for z in e["werte"]], float).reshape(-1, 6)
                if len(feld) != len(spuren.zeiten) or not np.isfinite(feld).all():
                    return None
                von, bis = (None if v is None else float(v) for v in e["bereich"])
                spuren.spuren[id_], spuren.kennungen[id_] = feld, str(e["kennung"])
                spuren.bereiche[id_] = (von, bis)
            return spuren
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return None


def _angleichen(von, nach):
    """Ähnlichkeit der ersten Lage zu einem Anker, der verschoben, gedreht oder skaliert sein darf."""
    if len(von) == len(nach) and len(von) >= 2:
        a, b = von - von.mean(0), nach - nach.mean(0)
        nenner = float((a * a).sum())
        if nenner > 1e-9:
            c = float((a * b).sum()) / nenner
            s = float((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum()) / nenner
            if math.hypot(c, s) > 0.05:
                m = np.array([[c, -s, 0], [s, c, 0]])
                m[:, 2] = nach.mean(0) - m[:, :2] @ von.mean(0)
                return m
    a, b = ((p.min(0) + p.max(0)) / 2 for p in (von, nach))
    f = 1.0 if len(von) < 2 else max(0.05, float(np.ptp(nach, axis=0).max() / max(np.ptp(von, axis=0).max(), 1e-6)))
    return np.array([[f, 0, b[0] - f * a[0]], [0, f, b[1] - f * a[1]]])


def _grundlage(m, anker, groesse=(4000, 3000)):
    """Lage am Anker selbst, ohne Verfolgung (Seitenverhältnis 4:3 angenommen)."""
    mass = np.array(groesse, float)
    a = _angleichen(np.array(m.punkte, float) * mass, np.array(anker.punkte, float) * mass)
    x, y = _auf(a, np.array([mitte(m.art, m.punkte)]) * mass)[0] / mass
    return Lage(float(x), float(y), _skala(a), math.degrees(_winkel(a)))


def _zusammen(links, rechts, i, a, b, ort, grenze):
    """Vereinigt die Läufe von zwei Ankern im Bild i (Anker bei Bild a und b)."""
    if links is None or rechts is None:
        return links or rechts
    t = (i - a) / max(1, b - a)
    p, q = (_auf(m, ort[None])[0] for m in (links[0], rechts[0]))
    if np.hypot(*(p - q)) <= grenze and abs(math.log(_skala(links[0]) / _skala(rechts[0]))) < 0.25:
        return (1 - t) * links[0] + t * rechts[0], (1 - t) * links[1] + t * rechts[1]
    # Widerspruch: nahe am Anker gilt der Benutzer, dazwischen lieber nichts zeigen.
    return links if t < 0.3 else rechts if t > 0.7 else None


def verfolgen(quelle_video, markierungen, fortschritt=None, abbruch=None, vorhandene=None):
    """Verfolgt alle Markierungen durch das ganze Video -> Spuren. Blockiert, also im Thread aufrufen.

    fortschritt(anteil 0..1) läuft im aufrufenden Thread. abbruch: threading.Event oder Funktion -> bool;
    dann kommt Abgebrochen. vorhandene: frühere Spuren desselben Videos, unveränderte werden übernommen.
    """
    if len(markierungen) > MAX_MARKIERUNGEN:
        raise VerfolgungsFehler(f"Je Aufnahme sind höchstens {MAX_MARKIERUNGEN} Markierungen möglich.")

    def melden(anteil):
        pruefe_abbruch(abbruch)
        if fortschritt:
            fortschritt(min(1.0, anteil))

    melden(0.0)
    film = _Film(quelle_video, lambda a: melden(0.15 * a))
    kerne = max(2, min(6, (os.cpu_count() or 2) // 2))
    arbeiter = ThreadPoolExecutor(kerne, thread_name_prefix="verfolgung")
    try:
        spuren = Spuren(film.zeiten, film.ende)
        mass = np.array(film.groesse, float)
        plaene = []
        for m in markierungen:
            if vorhandene is not None and vorhandene.aktuell(m) and np.array_equal(
                    np.round(vorhandene.zeiten, 4), np.round(spuren.zeiten, 4)):
                spuren._setzen(m, vorhandene.spuren[m.id])
                continue
            # Zwei Anker im selben Bild: der spätere gilt.
            anker = {film.index(a.zeit): a for a in m.alle_anker()}
            plaene.append((m, sorted(anker.items()), {}))
        vor, zurueck = [], []
        for m, anker, laeufe in plaene:
            for k, (i, a) in enumerate(anker):
                form = umriss(type(m)(m.id, m.art, a.punkte), film.groesse)
                if m.art == "punkt":
                    w = np.linspace(0, 2 * np.pi, 24, endpoint=False)
                    form = form + 13 * max(mass) / 640 * np.stack([np.cos(w), np.sin(w)], 1)
                laeufe[k, 1] = _Lauf(film, i, anker[k + 1][0] if k + 1 < len(anker) else len(film) - 1, form)
                laeufe[k, -1] = _Lauf(film, i, anker[k - 1][0] if k else 0, form)
                vor.append(laeufe[k, 1])
                zurueck.append(laeufe[k, -1])
                melden(0.15)
        _durchlauf(film, arbeiter, vor, 1, lambda a: melden(0.15 + 0.42 * a))
        _durchlauf(film, arbeiter, zurueck, -1, lambda a: melden(0.57 + 0.42 * a))
        for m, anker, laeufe in plaene:
            spuren._setzen(m, _auswerten(film, m, anker, laeufe, mass))
        melden(1.0)
        return spuren
    finally:
        arbeiter.shutdown(wait=True, cancel_futures=True)
        film.schliessen()


def _durchlauf(film, arbeiter, laeufe, richtung, melden):
    """Alle Läufe einer Richtung gemeinsam, damit jedes Bild nur einmal aufbereitet wird."""
    laeufe = [l for l in laeufe if l.brauchbar and l.i != l.ende]
    if not laeufe:
        return
    i = min(l.i for l in laeufe) if richtung > 0 else max(l.i for l in laeufe)
    ziel = max(l.ende for l in laeufe) if richtung > 0 else min(l.ende for l in laeufe)
    weite, start, voraus = abs(ziel - i), i, {}
    while i != ziel:
        for k in range(4):
            j = i + richtung * k - (richtung < 0)
            if j not in voraus and 0 <= j < len(film) - 1:
                voraus[j] = arbeiter.submit(film.fluss, j)
        voraus.pop(i - (richtung < 0)).result()
        list(arbeiter.map(_Lauf.schritt, [l for l in laeufe if l.i == i and l.i != l.ende]))
        i += richtung
        melden(abs(i - start) / weite)


def _auswerten(film, m, anker, laeufe, mass):
    feld = np.zeros((len(film), 6))
    grund = np.array(m.punkte, float) * mass
    ort = np.array(mitte(m.art, m.punkte)) * mass
    teile = {k: l.ergebnis(anker[k[0]][0]) for k, l in laeufe.items()}
    basis = [_angleichen(grund, np.array(a.punkte, float) * mass) for _, a in anker]
    grenze = 8 * max(mass) / 640

    def hole(k, richtung, i):
        e = teile[k, richtung].get(i)
        return e and (_nach(e[0], basis[k]), e[1])

    for i in range(len(film)):
        k = int(np.searchsorted([a for a, _ in anker], i, "right")) - 1
        if k < 0:
            e = hole(0, -1, i)
        elif k == len(anker) - 1:
            e = hole(k, 1, i)
        else:
            e = _zusammen(hole(k, 1, i), hole(k + 1, -1, i), i, anker[k][0], anker[k + 1][0], ort, grenze)
        if e:
            x, y = _auf(e[0], ort[None])[0] / mass
            feld[i] = 1, x, y, _skala(e[0]), math.degrees(_winkel(e[0])), e[1]
    return feld
