"""Beschriftete Markierungen: Datenmodell, Zeichnen, Beidatei, Foto-Export. Ohne Qt.

Alle Koordinaten sind 0..1 im Original (x nach rechts, y nach unten). Drehung und Größe werden in
Bildpunkten gerechnet, damit Kreise auch bei 4:3 Kreise bleiben.
"""
import json
import math
import os
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

MAX_MARKIERUNGEN = 10
MAX_TEXT = 500
ORDNER = "Markierungen"
ARTEN = ("kreis", "frei", "punkt")

# Auf möglichst großen Abstand auch bei Rot-, Grün- und Blauschwäche gerechnet; die Farben
# unterscheiden sich deshalb bewusst auch in der Helligkeit.
FARBEN: list[tuple[str, str]] = [
    ("Gelb", "#D4DF07"), ("Magenta", "#FF12B9"), ("Hellblau", "#5ED7FF"), ("Orange", "#C7800D"),
    ("Weiß", "#FFFFFF"), ("Blau", "#1B95FF"), ("Rot", "#B20000"), ("Petrolgrün", "#006666"),
    ("Rosa", "#F9A3A3"), ("Violett", "#42168B"),
]
_DUNKEL, _HELL, _SCHILD = (12, 24, 28), (255, 255, 255), (22, 38, 13)


class MarkierungsFehler(Exception):
    """Verständliche deutsche Meldung für den Benutzer."""


@dataclass
class Anker:
    """Vom Benutzer bestätigte Lage zu einem anderen Zeitpunkt (Korrektur)."""
    zeit: float
    punkte: list[tuple[float, float]]


@dataclass
class Markierung:
    """punkte je Art:
    kreis: Mitte, Randpunkt [, zweiter Randpunkt]. Mit einem Randpunkt ein echter Kreis, mit zweien eine
           Ellipse, deren (halbe) Achsen von der Mitte zu den beiden Randpunkten laufen.
    frei:  Eckpunkte einer geschlossenen Fläche, mindestens 3.
    punkt: genau ein Punkt.
    """
    id: str
    art: str
    punkte: list[tuple[float, float]]
    text: str = ""
    farbe: int = 0
    zeit: float = 0.0
    von: float | None = None
    bis: float | None = None
    anker: list[Anker] = field(default_factory=list)

    @staticmethod
    def neu(art, punkte, text="", farbe=0, zeit=0.0):
        return Markierung(uuid.uuid4().hex[:12], art, [tuple(p) for p in punkte], text, farbe, zeit)

    def alle_anker(self):
        """Erste Lage und Korrekturen, nach Zeit; eine Korrektur zur selben Zeit ersetzt die ältere."""
        nach_zeit = {round(a.zeit, 3): a for a in [Anker(self.zeit, self.punkte), *self.anker]}
        return [nach_zeit[z] for z in sorted(nach_zeit)]

    def korrigieren(self, zeit, punkte):
        """Benutzer hat die Markierung zu dieser Zeit verschoben. Danach neu verfolgen."""
        punkte = [tuple(p) for p in punkte]
        if abs(zeit - self.zeit) < 0.02:
            self.punkte = punkte
        else:
            self.anker = [a for a in self.anker if abs(a.zeit - zeit) >= 0.02] + [Anker(zeit, punkte)]

    def im_bereich(self, zeit):
        return (self.von is None or zeit >= self.von) and (self.bis is None or zeit <= self.bis)


@dataclass(frozen=True)
class Lage:
    """Wo eine Markierung in einem Videobild sitzt, bezogen auf Markierung.punkte."""
    x: float                   # Mitte, 0..1 im Original
    y: float
    skala: float = 1.0
    drehung: float = 0.0       # Grad im Uhrzeigersinn
    sicherheit: float = 1.0    # 0..1
    sichtbar: bool = True
    deckkraft: float = 1.0     # weiches Ein- und Ausblenden


def mitte(art, punkte):
    """Bezugspunkt für Lage.x/y."""
    if art == "frei":
        xs, ys = zip(*punkte)
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return tuple(punkte[0])


# --- Ausrichtung: erst drehen (im Uhrzeigersinn), dann links/rechts spiegeln, wie aufnahme.umformen ---

def ausrichten(punkte, ausrichtung):
    """Originalkoordinaten -> Koordinaten im gedrehten, dann gespiegelten Bild."""
    p = np.asarray(punkte, float).reshape(-1, 2)
    x, y = p[:, 0], p[:, 1]
    x, y = {0: (x, y), 90: (1 - y, x), 180: (1 - x, 1 - y), 270: (y, 1 - x)}[int(ausrichtung[0]) % 360]
    return np.stack([1 - x if ausrichtung[1] else x, y], 1)


def zurueckrechnen(punkte, ausrichtung):
    """Umkehrung von ausrichten(), etwa für Mausklicks im gedrehten Bild."""
    p = np.array(punkte, float).reshape(-1, 2)
    if ausrichtung[1]:
        p[:, 0] = 1 - p[:, 0]
    return ausrichten(p, (-int(ausrichtung[0]) % 360, False))


def umriss(markierung, groesse, lage=None, ausrichtung=(0, False)):
    """Umriss in Bildpunkten des gezeigten Bildes (N×2). groesse = (Breite, Höhe) dieses Bildes."""
    breite, hoehe = groesse
    if int(ausrichtung[0]) % 180:
        breite, hoehe = hoehe, breite
    mass = np.array([breite, hoehe], float)
    p = np.asarray(markierung.punkte, float).reshape(-1, 2) * mass
    m = np.asarray(mitte(markierung.art, markierung.punkte), float) * mass
    if markierung.art == "punkt":
        p = p[:1]
    elif markierung.art == "kreis":
        a = p[1] - p[0] if len(p) > 1 else np.array([0.05 * breite, 0])
        b = p[2] - p[0] if len(p) > 2 else np.array([-a[1], a[0]])
        w = np.linspace(0, 2 * np.pi, 72, endpoint=False)[:, None]
        p = p[0] + a * np.cos(w) + b * np.sin(w)
    if lage is not None:
        w = math.radians(lage.drehung)
        c, s = math.cos(w) * lage.skala, math.sin(w) * lage.skala
        p = (p - m) @ np.array([[c, s], [-s, c]]) + np.array([lage.x, lage.y]) * mass
    return ausrichten(p / mass, ausrichtung) * np.asarray(groesse, float)


# --- Zeichnen ---

def _rgb(farbe):
    wert = FARBEN[int(farbe) % len(FARBEN)][1]
    return tuple(int(wert[i:i + 2], 16) for i in (1, 3, 5))


def _kontrast(rgb):
    """Helle Farben bekommen einen dunklen Saum, dunkle einen hellen."""
    return _DUNKEL if 0.3 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2] > 95 else _HELL


@lru_cache(maxsize=32)
def _schrift(groesse):
    wurzel = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for name in ("Barlow-SemiBold.ttf", "Barlow-Medium.ttf", "Barlow-Regular.ttf"):
        try:
            return ImageFont.truetype(os.path.join(wurzel, "data", "schrift", name), groesse)
        except OSError:
            pass
    return ImageFont.load_default(groesse)


def _umbrechen(text, schrift, breite, zeilen):
    """Höchstens so viele Zeilen; Überlanges endet mit Auslassungszeichen."""
    fertig, zeile = [], ""
    for wort in text.split():
        versuch = f"{zeile} {wort}".strip()
        if schrift.getlength(versuch) <= breite:
            zeile = versuch
            continue
        if zeile:
            fertig.append(zeile)
        while schrift.getlength(wort) > breite and len(fertig) < zeilen:
            n = len(wort) - 1
            while n > 1 and schrift.getlength(wort[:n] + "-") > breite:
                n -= 1
            fertig.append(wort[:n] + "-")
            wort = wort[n:]
        zeile = wort
        if len(fertig) >= zeilen:
            break
    if zeile:
        fertig.append(zeile)
    if len(fertig) > zeilen:
        fertig = fertig[:zeilen]
        letzte = fertig[-1].rstrip("- ")
        while letzte and schrift.getlength(letzte + "…") > breite:
            letzte = letzte[:-1].rstrip()
        fertig[-1] = letzte + "…"
    return fertig


@lru_cache(maxsize=256)
def _schild(text, farbe, groesse, breite, zeilen):
    """Fertiges Schild als (RGB, Deckung 0..1), wird bei Videos wiederverwendet."""
    schrift = _schrift(groesse)
    inhalt = _umbrechen(text, schrift, breite, zeilen)
    oben, unten = schrift.getmetrics()
    zeile, rand = oben + unten, max(3, round(groesse * 0.32))
    balken = max(4, round(groesse * 0.36))
    b = math.ceil(max(schrift.getlength(z) for z in inhalt)) + 3 * rand + balken
    h = zeile * len(inhalt) + 2 * max(2, rand // 2)
    farb, vier = _rgb(farbe), 4
    form = Image.new("L", (b * vier, h * vier))
    ImageDraw.Draw(form).rounded_rectangle((0, 0, b * vier - 1, h * vier - 1), rand * vier, fill=255)
    deckung = np.asarray(form.resize((b, h), Image.Resampling.BOX), np.float32)[..., None] / 255
    bild = Image.new("RGB", (b, h), _SCHILD)
    stift = ImageDraw.Draw(bild)
    stift.rectangle((0, 0, balken - 1, h), fill=farb)
    stift.line((balken, 0, balken, h), fill=_kontrast(farb), width=1)
    for i, z in enumerate(inhalt):
        stift.text((balken + rand + 1, max(2, rand // 2) + i * zeile), z, font=schrift, fill=(237, 244, 242))
    return np.asarray(bild, np.float32), deckung * 0.94


def _naechster(rechteck, punkte):
    """Kürzeste Verbindung Rechteck-Umriss -> (Abstand, Punkt am Rechteck, Punkt am Umriss)"""
    x, y, b, h = rechteck
    am = np.stack([np.clip(punkte[:, 0], x, x + b), np.clip(punkte[:, 1], y, y + h)], 1)
    d = np.hypot(*(am - punkte).T)
    i = int(d.argmin())
    return d[i], am[i], punkte[i]


def _schneidet(a, b, c, d):
    def seite(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return seite(a, b, c) * seite(a, b, d) < 0 and seite(c, d, a) * seite(c, d, b) < 0


def _linie_trifft(a, b, r):
    """Führt die Strecke a-b durch das Rechteck r?"""
    x, y, w, h = r
    t = np.linspace(0, 1, 24)[:, None]
    p = np.asarray(a) * (1 - t) + np.asarray(b) * t
    return bool(((p[:, 0] > x) & (p[:, 0] < x + w) & (p[:, 1] > y) & (p[:, 1] < y + h)).any())


class _Platz:
    """Sucht freie Plätze für die Schilder eines Bildes."""

    def __init__(self, groesse, umrisse, abstand):
        self.b, self.h = groesse
        self.abstand = abstand
        self.schilder, self.linien = [], []
        self.teiler = max(1, min(groesse) // 160)
        maske = np.zeros((self.h // self.teiler + 1, self.b // self.teiler + 1), np.uint8)
        for u in umrisse:
            cv2.fillPoly(maske, [np.round(u / self.teiler).astype(np.int32)], 1)
        self.maske = maske
        self.summe = cv2.integral(maske)

    def verdeckt(self, x, y, b, h):
        """Anteil der Schildfläche über markierten Stellen."""
        t, (hoch, breit) = self.teiler, self.maske.shape
        x0, x1 = (np.clip(np.asarray(v) // t, 0, breit).astype(int) for v in (x, x + b + t))
        y0, y1 = (np.clip(np.asarray(v) // t, 0, hoch).astype(int) for v in (y, y + h + t))
        s = self.summe
        return (s[y1, x1] - s[y0, x1] - s[y1, x0] + s[y0, x0]) / np.maximum(1, (y1 - y0) * (x1 - x0))

    def _ueberlappt(self, x, y, b, h):
        rand = self.abstand * 0.4
        treffer = np.zeros(np.shape(x), bool)
        for sx, sy, sb, sh in self.schilder:
            treffer |= (x < sx + sb + rand) & (x + b + rand > sx) & (y < sy + sh + rand) & (y + h + rand > sy)
        return treffer

    def bisher(self, wunsch, b, h, umriss_, erlaubt):
        """Alter Platz im Video: bleibt, solange er noch taugt, sonst None."""
        x = min(max(wunsch[0], 2), max(2, self.b - b - 2))
        y = min(max(wunsch[1], 2), max(2, self.h - h - 2))
        d, a, e = _naechster((x, y, b, h), umriss_)
        if (self._ueberlappt(x, y, b, h) or self.verdeckt(x, y, b, h) > erlaubt + 0.12
                or d > 0.4 * min(self.b, self.h)
                or any(_linie_trifft(a, e, s) for s in self.schilder)):
            return None
        return x, y, b, h

    def suchen(self, b, h, umriss_, nahe=None):
        """-> (Rechteck, frei von anderen Schildern?)"""
        schritt = max(3, h // 4)
        xs = np.unique(np.append(np.arange(3, max(4, self.b - b - 3), schritt), max(0, self.b - b - 3)))
        ys = np.unique(np.append(np.arange(3, max(4, self.h - h - 3), schritt), max(0, self.h - h - 3)))
        x, y = (g.ravel().astype(float) for g in np.meshgrid(xs, ys))
        p = umriss_[::max(1, len(umriss_) // 16)]
        dx = np.maximum(0, np.maximum(x[:, None] - p[:, 0], p[:, 0] - x[:, None] - b))
        dy = np.maximum(0, np.maximum(y[:, None] - p[:, 1], p[:, 1] - y[:, None] - h))
        d = np.sqrt((dx * dx + dy * dy).min(1))
        kurz = min(self.b, self.h)
        voll = self._ueberlappt(x, y, b, h)
        kosten = (1000.0 * voll + 25 * self.verdeckt(x, y, b, h) + 14 * d / kurz
                  + 3 * np.maximum(0, 1 - d / self.abstand))
        for a, e in self.linien:                      # keine fremde Linie zudecken
            t = np.linspace(0, 1, 9)
            lx, ly = a[0] + t * (e[0] - a[0]), a[1] + t * (e[1] - a[1])
            kosten += 6 * ((lx > x[:, None]) & (lx < x[:, None] + b)
                           & (ly > y[:, None]) & (ly < y[:, None] + h)).any(1)
        if nahe is not None:
            kosten += 4 * np.hypot(x - nahe[0], y - nahe[1]) / kurz
        beste, wert = None, np.inf
        for i in np.argsort(kosten, kind="stable")[:60]:
            if kosten[i] >= wert:
                break
            r = (x[i], y[i], b, h)
            _, a, e = _naechster(r, umriss_)
            k = kosten[i] + 8 * sum(_linie_trifft(a, e, s) for s in self.schilder)
            k += 8 * sum(_schneidet(a, e, *l) for l in self.linien)
            t = np.linspace(0, 0.92, 12)[:, None]     # Linie nicht quer über andere Markierungen
            weg = ((a + t * (e - a)) / self.teiler).astype(int)
            weg = weg[(weg >= 0).all(1) & (weg[:, 0] < self.maske.shape[1]) & (weg[:, 1] < self.maske.shape[0])]
            k += 4 * float(self.maske[weg[:, 1], weg[:, 0]].mean()) if len(weg) else 0
            if k < wert:
                beste, wert = (r, not voll[i]), k
        return beste

    def belegen(self, r, linie):
        self.schilder.append(r)
        self.linien.append(linie)


def _striche(feld, zuege, farbe, dicke, saum, deckkraft):
    """Weiche Linien mit Kontrastsaum. zuege: [(Punkte, geschlossen)]"""
    rand = dicke + 2 * saum + 3
    alle = np.concatenate([p for p, _ in zuege])
    hoch, breit = feld.shape[:2]
    x0, y0 = np.clip(np.floor(alle.min(0)) - rand, 0, (breit, hoch)).astype(int)
    x1, y1 = np.clip(np.ceil(alle.max(0)) + rand, 0, (breit, hoch)).astype(int)
    if x1 <= x0 or y1 <= y0:
        return
    teil = feld[y0:y1, x0:x1]
    ziel = np.ascontiguousarray(teil)
    if ziel is teil:
        ziel = teil.copy()
    for ton, d in ((_kontrast(farbe), dicke + 2 * saum), (farbe, dicke)):
        for p, zu in zuege:
            cv2.polylines(ziel, [np.round((p - (x0, y0)) * 16).astype(np.int32)], zu, ton, d, cv2.LINE_AA, 4)
    teil[:] = ziel if deckkraft >= 0.995 else cv2.addWeighted(ziel, deckkraft, teil, 1 - deckkraft, 0)


def _einsetzen(feld, schild, x, y, deckkraft):
    bild, deckung = schild
    hoch, breit = feld.shape[:2]
    x, y = round(x), round(y)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(breit, x + bild.shape[1]), min(hoch, y + bild.shape[0])
    if x1 <= x0 or y1 <= y0:
        return
    aus = np.s_[y0 - y:y1 - y, x0 - x:x1 - x]
    a = deckung[aus] * deckkraft
    feld[y0:y1, x0:x1] = feld[y0:y1, x0:x1] * (1 - a) + bild[aus] * a + 0.5


def _auf_feld(feld, markierungen, lagen, ausrichtung, gedaechtnis):
    """Zeichnet direkt in ein beschreibbares RGB-Feld (H×B×3, uint8)."""
    hoch, breit = feld.shape[:2]
    kurz = min(hoch, breit)
    groesse = max(9, round(kurz * 0.036))
    dicke, saum = max(2, round(kurz * 0.005)), max(1, round(kurz * 0.0025))
    ring = max(5.0, kurz * 0.016)
    sichtbar = []
    for m in markierungen[:MAX_MARKIERUNGEN]:
        lage = None
        if lagen is not None:
            lage = lagen.get(m.id)
            if lage is None or not lage.sichtbar or lage.deckkraft <= 0.01:
                continue
        u = umriss(m, (breit, hoch), lage, ausrichtung)
        punkt = u[0]
        if m.art == "punkt":
            w = np.linspace(0, 2 * np.pi, 32, endpoint=False)
            u = punkt + ring * np.stack([np.cos(w), np.sin(w)], 1)
        drin = u[(u[:, 0] >= 0) & (u[:, 0] < breit) & (u[:, 1] >= 0) & (u[:, 1] < hoch)]
        sichtbar.append((m, u, punkt, drin, 1.0 if lage is None else lage.deckkraft))

    for m, u, punkt, _, deck in sichtbar:
        zuege = [(u, True)]
        if m.art == "punkt":
            zuege.append((np.stack([punkt, punkt + 0.1]), False))
        _striche(feld, zuege, _rgb(m.farbe), dicke, saum, deck)

    platz = _Platz((breit, hoch), [s[1] for s in sichtbar], groesse * 0.8)
    gedaechtnis = {} if gedaechtnis is None else gedaechtnis
    schilder = []
    # Wer im vorigen Videobild schon einen Platz hatte, darf ihn zuerst behalten.
    for m, u, punkt, drin, deck in sorted(sichtbar, key=lambda s: s[0].id not in gedaechtnis):
        text = " ".join(m.text.split())
        if not text or not len(drin):
            continue
        r = None
        bezug = (u.min(0) + u.max(0)) / 2
        alt = gedaechtnis.get(m.id)
        for breite, zeilen in ((0.34, 2), (0.24, 1), (0.13, 1)):
            schild = _schild(text, m.farbe, groesse, round(breit * breite), zeilen)
            h, b = schild[1].shape[:2]
            if alt:
                if alt[3] != (b, h):
                    continue
                r = platz.bisher(bezug + alt[0], b, h, drin, alt[1])
                if r:
                    break
        if not r:
            nahe = bezug + alt[0] if alt else None
            for breite, zeilen in ((0.34, 2), (0.24, 1), (0.13, 1)):
                schild = _schild(text, m.farbe, groesse, round(breit * breite), zeilen)
                h, b = schild[1].shape[:2]
                r, frei = platz.suchen(b, h, drin, nahe)
                if frei:
                    break
            # Der Versatz wird nur bei der Suche gemerkt, sonst wandert er am Bildrand davon.
            gedaechtnis[m.id] = (np.array(r[:2]) - bezug, float(platz.verdeckt(*r)), None, (b, h))
        abstand, a, e = _naechster(r, drin)
        platz.belegen(r, (a, e))
        schilder.append((m, schild, r, abstand, a, e, deck))
    for m, schild, r, abstand, a, e, deck in schilder:
        if abstand > dicke + saum:
            _striche(feld, [(np.stack([a, e]), False)], _rgb(m.farbe), max(1, dicke - 1), saum, deck)
    for m, schild, r, abstand, a, e, deck in schilder:
        _einsetzen(feld, schild, r[0], r[1], deck)
    return feld


def zeichnen(bild, markierungen, lagen=None, ausrichtung=(0, False)):
    """Neues RGB-Bild mit Markierungen, Führungslinien und Schildern; das übergebene bleibt unverändert.

    lagen: {id: Lage}, etwa Spuren.lagen(zeit). Ohne Eintrag oder nicht sichtbar = nicht gezeichnet.
    ausrichtung = (Drehung 0/90/180/270 im Uhrzeigersinn, gespiegelt): Das Bild ist bereits erst gedreht
    und dann links/rechts gespiegelt; die Markierungen gelten fürs Original. Die Schrift bleibt aufrecht.
    """
    feld = np.array(bild.convert("RGB"))
    return Image.fromarray(_auf_feld(feld, markierungen, lagen, ausrichtung, None))


def videozeichner(markierungen, spuren):
    """-> Funktion (rgb, quellzeit, ausrichtung=(0, False)) für video_nachbearbeitung.video_bearbeiten.

    rgb darf ein numpy-Feld oder PIL-Bild sein, zurück kommt ein neues derselben Art. Schilder behalten
    von Bild zu Bild ihren Platz, deshalb je Durchlauf eine eigene Funktion holen.
    """
    markierungen = [replace(m) for m in markierungen]
    gedaechtnis, letzte = {}, [None]

    def zeichner(rgb, quellzeit, ausrichtung=(0, False)):
        neu = (rgb.size if isinstance(rgb, Image.Image) else rgb.shape, tuple(ausrichtung))
        if letzte[0] is None or neu != letzte[0][1] or not -0.01 <= quellzeit - letzte[0][0] < 1:
            gedaechtnis.clear()
        letzte[0] = quellzeit, neu
        lagen = spuren.lagen(quellzeit, markierungen)
        for id_ in [i for i in gedaechtnis if i not in lagen or not lagen[i].sichtbar]:
            del gedaechtnis[id_]
        if isinstance(rgb, Image.Image):
            return Image.fromarray(_auf_feld(np.array(rgb.convert("RGB")), markierungen, lagen,
                                             ausrichtung, gedaechtnis))
        return _auf_feld(np.array(rgb), markierungen, lagen, ausrichtung, gedaechtnis)
    return zeichner


def foto_exportieren(quelle, ziel, markierungen):
    """Schreibt eine neue Datei mit eingezeichneten Markierungen. Format nach der Endung von ziel."""
    try:
        if os.path.exists(ziel) and os.path.samefile(quelle, ziel):
            raise MarkierungsFehler("Das Original bleibt immer erhalten. Bitte einen anderen Namen wählen.")
        with Image.open(quelle) as original:
            bild = ImageOps.exif_transpose(original)
            exif, profil = bild.getexif(), original.info.get("icc_profile")
            bild = zeichnen(bild, markierungen)
        endung = os.path.splitext(ziel)[1].lower()
        art = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}.get(endung)
        if art is None:
            raise MarkierungsFehler("Fotos lassen sich nur als JPG oder PNG speichern.")
        wahl = {"quality": 95, "subsampling": 0} if art == "JPEG" else {}
        if profil:
            wahl["icc_profile"] = profil
        _atomar(ziel, lambda datei: bild.save(datei, art, exif=exif, **wahl))
    except (OSError, ValueError, SyntaxError) as fehler:
        raise MarkierungsFehler(f"Das markierte Foto konnte nicht gespeichert werden: {fehler}") from fehler
    return ziel


# --- Beidatei ---
# Ort: sichtbarer Unterordner „Markierungen“ neben der Aufnahme, eine Datei je Foto oder Video. So wandern die
# Markierungen beim Kopieren oder Sichern des Aufnahmeordners mit (anders als in einem Programmordner), man
# erkennt ohne Programm, wozu die Dateien gehören, und die Galerie sieht sie nicht, denn sie liest keine
# Unterordner. Ein Punkt-Ordner wäre nur unter Linux versteckt und ginge beim Kopieren leicht verloren.

def beidatei(mediendatei, zusatz=""):
    ordner, name = os.path.split(os.path.abspath(mediendatei))
    return os.path.join(ordner, ORDNER, name + zusatz + ".json")


def _atomar(pfad, schreiben):
    """Erst vollständig daneben schreiben, dann tauschen."""
    nummer, neben = tempfile.mkstemp(prefix=".neu-", dir=os.path.dirname(os.path.abspath(pfad)))
    try:
        with os.fdopen(nummer, "wb") as datei:
            schreiben(datei)
            datei.flush()
            os.fsync(datei.fileno())
        if os.name == "posix":
            maske = os.umask(0)
            os.umask(maske)
            os.chmod(neben, 0o666 & ~maske)
        os.replace(neben, pfad)
    except BaseException:
        try:
            os.unlink(neben)
        except OSError:
            pass
        raise


def schreibe_json(pfad, daten):
    text = json.dumps(daten, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    try:
        os.makedirs(os.path.dirname(pfad), exist_ok=True)
        _atomar(pfad, lambda datei: datei.write(text))
    except OSError as fehler:
        raise MarkierungsFehler(f"Die Markierungen konnten nicht gespeichert werden: {fehler}") from fehler


def _zahl(wert, unten=-1e6, oben=1e6):
    if isinstance(wert, bool) or not isinstance(wert, (int, float)) or not unten <= wert <= oben:
        raise ValueError("keine gültige Zahl")
    return float(wert)


def _punkte(werte, art):
    p = [(_zahl(x, -10, 10), _zahl(y, -10, 10)) for x, y in werte]
    if not {"kreis": 2 <= len(p) <= 3, "frei": 3 <= len(p) <= 5000, "punkt": len(p) == 1}[art]:
        raise ValueError("falsche Zahl von Punkten")
    return p


def _lesen(e):
    if e["art"] not in ARTEN or not isinstance(e["id"], str) or not e["id"]:
        raise ValueError("unbekannte Markierung")
    von, bis = (None if e.get(k) is None else _zahl(e[k]) for k in ("von", "bis"))
    return Markierung(
        e["id"], e["art"], _punkte(e["punkte"], e["art"]), str(e.get("text", ""))[:MAX_TEXT],
        int(_zahl(e.get("farbe", 0))) % len(FARBEN), _zahl(e.get("zeit", 0.0)), von, bis,
        [Anker(_zahl(a["zeit"]), _punkte(a["punkte"], e["art"])) for a in e.get("anker", [])])


def laden(mediendatei):
    """Markierungen einer Aufnahme, ohne Beidatei []. Beschädigtes wird übersprungen und als
    „….defekt“ aufgehoben, damit das nächste Speichern nichts vernichtet."""
    pfad = beidatei(mediendatei)
    try:
        with open(pfad, "rb") as datei:
            roh = datei.read()
    except FileNotFoundError:
        return []
    except OSError as fehler:
        raise MarkierungsFehler(f"Die Markierungen konnten nicht gelesen werden: {fehler}") from fehler
    gut, kaputt = [], False
    try:
        eintraege = json.loads(roh.decode("utf-8"))["markierungen"]
        if not isinstance(eintraege, list):
            raise ValueError("keine Liste")
    except (ValueError, KeyError, TypeError, RecursionError):
        eintraege, kaputt = [], True
    for e in eintraege:
        try:
            m = _lesen(e)
            if len(gut) >= MAX_MARKIERUNGEN or any(m.id == a.id for a in gut):
                raise ValueError("doppelt oder zu viele")
            gut.append(m)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            kaputt = True
    if kaputt:
        try:
            shutil.copyfile(pfad, pfad + ".defekt")
        except OSError:
            pass
    return gut


def speichern(mediendatei, markierungen):
    """Schreibt die Beidatei neu; ohne Markierungen wird sie entfernt."""
    if len(markierungen) > MAX_MARKIERUNGEN:
        raise MarkierungsFehler(f"Je Aufnahme sind höchstens {MAX_MARKIERUNGEN} Markierungen möglich.")
    if not markierungen:
        return loeschen(mediendatei)
    eintraege = []
    for m in markierungen:
        e = {"id": m.id, "art": m.art, "punkte": [[round(float(v), 6) for v in p] for p in m.punkte],
             "text": m.text[:MAX_TEXT], "farbe": int(m.farbe), "zeit": float(m.zeit),
             "von": None if m.von is None else float(m.von), "bis": None if m.bis is None else float(m.bis),
             "anker": [{"zeit": float(a.zeit), "punkte": [[round(float(v), 6) for v in p] for p in a.punkte]}
                       for a in m.anker]}
        try:
            _lesen(e)                   # nichts schreiben, was sich nicht wieder laden lässt
        except (ValueError, KeyError, TypeError) as fehler:
            raise MarkierungsFehler(f"Die Markierung „{m.text}“ ist ungültig: {fehler}") from fehler
        eintraege.append(e)
    schreibe_json(beidatei(mediendatei), {"version": 1, "datei": os.path.basename(mediendatei),
                                          "markierungen": eintraege})


def loeschen(mediendatei):
    """Entfernt Beidatei und Spuren, etwa wenn die Aufnahme gelöscht wird."""
    for pfad in (beidatei(mediendatei), beidatei(mediendatei, ".spuren")):
        try:
            os.unlink(pfad)
        except FileNotFoundError:
            pass
        except OSError as fehler:
            raise MarkierungsFehler(f"Die Markierungen konnten nicht gelöscht werden: {fehler}") from fehler
    try:
        os.rmdir(os.path.dirname(beidatei(mediendatei)))      # nur, wenn leer
    except OSError:
        pass
