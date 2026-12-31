"""Fotos und Videos speichern. Ohne Qt, damit es sich allein testen lässt."""
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime

from PIL import Image

BILDRATE = 30
OHNE_BILD_ENDE = 30.0                 # so lange wird ein Standbild überbrückt
PLATZ_START = 500 * 1024 * 1024
PLATZ_ENDE = 200 * 1024 * 1024


# Unter Windows darf kein Konsolenfenster aufspringen.
OHNE_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class AufnahmeFehler(Exception):
    """Verständliche deutsche Meldung für den Benutzer."""


def ffmpeg_pfad():
    """Mitgeliefertes ffmpeg, sonst das vom System, sonst None."""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return shutil.which("ffmpeg")


def video_vorschau(pfad, breite=800):
    """-> (erstes Bild oder None, Dauer in Sekunden oder None)"""
    ffmpeg = ffmpeg_pfad()
    if not ffmpeg:
        return None, None
    try:
        lauf = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", "file:" + pfad, "-frames:v", "1",
             "-vf", f"scale='min({breite},iw)':-2", "-f", "image2pipe", "-c:v", "png", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, creationflags=OHNE_FENSTER)
        laenge = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", lauf.stderr)
        dauer = int(laenge[1]) * 3600 + int(laenge[2]) * 60 + float(laenge[3]) if laenge else None
        return Image.open(io.BytesIO(lauf.stdout)).convert("RGB"), dauer
    except (OSError, subprocess.SubprocessError):
        return None, None


def neue_datei(ordner, endung, jetzt=None):
    """Legt eine leere Datei mit Zeitstempel an, überschreibt nie etwas."""
    os.makedirs(ordner, exist_ok=True)
    return _anlegen(ordner, "Endoskop_" + (jetzt or datetime.now()).strftime("%Y-%m-%d_%H-%M-%S"), endung)


def _anlegen(ordner, stamm, endung):
    nummer = 1
    while True:
        zusatz = "" if nummer == 1 else f"_{nummer}"
        pfad = os.path.join(ordner, stamm + zusatz + endung)
        try:
            os.close(os.open(pfad, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
            return pfad
        except FileExistsError:
            nummer += 1


# Abgeleitete Dateien heißen wie das Original mit einer dieser Endungen am Namen.
KENNUNGEN = {"bestes-foto": "Bestes Foto", "verbessert": "Verbessert", "markiert": "Markiert",
             "bearbeitet": "Bearbeitet"}
_ABLEGER = re.compile(rf"(.+?)_({'|'.join(KENNUNGEN)})(?:_\d+)?$")


def zerlegen(pfad):
    """-> (Name des Originals ohne Endung, Kennung oder None)"""
    stamm = os.path.splitext(os.path.basename(pfad))[0]
    treffer = _ABLEGER.match(stamm)
    return (treffer[1], treffer[2]) if treffer else (stamm, None)


def ableger_datei(original, kennung, endung=None):
    """Legt neben dem Original eine leere Datei für eine abgeleitete Fassung an, überschreibt nie etwas."""
    stamm = f"{zerlegen(original)[0]}_{kennung}"
    return _anlegen(os.path.dirname(original), stamm, endung or os.path.splitext(original)[1])


def umformen(bild, drehung=0, gespiegelt=False):
    """Erst im Uhrzeigersinn drehen, dann links/rechts spiegeln."""
    schritt = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
               270: Image.Transpose.ROTATE_90}.get(drehung % 360)
    if schritt is not None:
        bild = bild.transpose(schritt)
    if gespiegelt:
        bild = bild.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return bild


def speichere_foto(jpeg, ordner, drehung=0, gespiegelt=False):
    pfad = None
    try:
        if drehung % 360 or gespiegelt:
            puffer = io.BytesIO()
            bild = umformen(Image.open(io.BytesIO(jpeg)).convert("RGB"), drehung, gespiegelt)
            bild.save(puffer, "JPEG", quality=95, subsampling=0)
            jpeg = puffer.getvalue()
        pfad = neue_datei(ordner, ".jpg")
        with open(pfad, "wb") as datei:
            datei.write(jpeg)
        return pfad
    except Exception as fehler:
        if pfad:
            _loeschen(pfad)
        raise AufnahmeFehler(f"Das Foto konnte nicht gespeichert werden: {fehler}") from fehler


def speichere_ableger(bild, original, kennung, drehung=0, gespiegelt=False):
    """Speichert ein errechnetes PIL-Bild als eigene Datei neben dem Original."""
    pfad = None
    try:
        pfad = ableger_datei(original, kennung, ".jpg")
        umformen(bild, drehung, gespiegelt).save(pfad, "JPEG", quality=95, subsampling=0)
        return pfad
    except Exception as fehler:
        if pfad:
            _loeschen(pfad)
        raise AufnahmeFehler(f"Das Foto konnte nicht gespeichert werden: {fehler}") from fehler


def _loeschen(pfad):
    try:
        os.unlink(pfad)
    except OSError:
        pass


def _einpassen(bild, groesse):
    """Bringt ein Bild auf die feste Videogröße, bei anderem Format mit schwarzem Rand."""
    breite, hoehe = groesse
    if 0 <= bild.width - breite <= 1 and 0 <= bild.height - hoehe <= 1:
        return bild.crop((0, 0, breite, hoehe)) if bild.size != groesse else bild
    faktor = min(breite / bild.width, hoehe / bild.height)
    klein = bild.resize((max(1, min(breite, round(bild.width * faktor))),
                         max(1, min(hoehe, round(bild.height * faktor)))),
                        Image.Resampling.BILINEAR)
    flaeche = Image.new("RGB", groesse)
    flaeche.paste(klein, ((breite - klein.width) // 2, (hoehe - klein.height) // 2))
    return flaeche


class Aufnahme:
    """Schreibt in einem eigenen Thread mit fester Bildrate nach der Uhr.

    Kommt kein neues Bild, wird das letzte wiederholt; kommen mehr, zählt das neueste.
    Dadurch entspricht die Videolänge immer der echten Zeit.
    on_ende(aufnahme) läuft im Schreib-Thread; danach stehen .pfad und .fehler fest.
    """

    def __init__(self, ordner, on_ende=None, ffmpeg=None):
        ffmpeg = ffmpeg or ffmpeg_pfad()
        if not ffmpeg or not shutil.which(ffmpeg):
            raise AufnahmeFehler("Für Videos fehlt das Programm ffmpeg. "
                                 "Bitte ffmpeg installieren.")
        try:
            self.pfad = neue_datei(ordner, ".mp4")
            frei = shutil.disk_usage(ordner).free
        except OSError as fehler:
            raise AufnahmeFehler(f"Im Video-Ordner kann nicht gespeichert werden: {fehler}") from fehler
        if frei < PLATZ_START:
            _loeschen(self.pfad)
            raise AufnahmeFehler("Zu wenig freier Speicherplatz für ein Video.")
        self.fehler = None
        self.hinweis = None
        self._ffmpeg = ffmpeg
        self._on_ende = on_ende
        self._bedingung = threading.Condition()
        self._neu = None
        self._letztes = time.monotonic()
        self._start = None
        self._ende = None
        self._prozess = None
        self._faden = threading.Thread(target=self._lauf, name="aufnahme")
        self._faden.start()

    def bild(self, jpeg, drehung=0, gespiegelt=False):
        """Blockiert nie; ein noch nicht verarbeitetes Bild wird ersetzt."""
        with self._bedingung:
            self._letztes = time.monotonic()
            self._neu = (jpeg, drehung, gespiegelt, self._letztes)
            self._bedingung.notify()

    def stopp(self):
        """Kehrt sofort zurück; die Datei ist nach warten() bzw. on_ende fertig."""
        with self._bedingung:
            if self._ende is None:
                self._ende = time.monotonic()
            self._bedingung.notify()

    def warten(self, timeout=None):
        self._faden.join(timeout)
        return not self._faden.is_alive()

    @property
    def dauer(self):
        if self._start is None:
            return 0.0
        return (self._ende or time.monotonic()) - self._start

    def _lauf(self):
        with tempfile.TemporaryFile() as meldungen:
            try:
                self._schreiben(meldungen)
            except AufnahmeFehler as fehler:
                self.fehler = str(fehler)
            except Exception as fehler:
                self.fehler = f"Die Aufnahme wurde abgebrochen: {fehler}"
            finally:
                self._aufraeumen()
        if self._on_ende:
            self._on_ende(self)

    def _aufraeumen(self):
        with self._bedingung:
            if self._ende is None:
                self._ende = time.monotonic()
        if self._prozess and self._prozess.poll() is None:
            try:
                self._prozess.stdin.close()
            except OSError:
                pass
            try:
                self._prozess.wait(30)
            except subprocess.TimeoutExpired:
                self._prozess.kill()
                self._prozess.wait()
        try:
            if os.path.getsize(self.pfad) == 0:
                os.unlink(self.pfad)
        except OSError:
            pass

    def _starte_ffmpeg(self, groesse, meldungen):
        # Eigene Sitzung: Strg+C oder ein Absturz der Oberfläche trifft ffmpeg nicht,
        # es sieht nur das Ende der Eingabe und schließt die Datei sauber ab.
        self._prozess = subprocess.Popen(
            [self._ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % groesse,
             "-framerate", str(BILDRATE), "-i", "-", "-an",
             "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", str(BILDRATE),
             "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-movflags", "+faststart", "file:" + self.pfad],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=meldungen,
            start_new_session=True, creationflags=OHNE_FENSTER)

    def _ffmpeg_fehler(self, meldungen):
        meldungen.seek(0)
        text = meldungen.read().decode("utf-8", "replace").strip()
        zeilen = "\n".join(text.splitlines()[-4:]) or f"Rückgabewert {self._prozess.returncode}"
        return AufnahmeFehler("Das Video konnte nicht richtig gespeichert werden.\n"
                              "Meldung von ffmpeg: " + zeilen)

    def _schreiben(self, meldungen):
        groesse = roh = None
        anzahl = 0
        naechste_pruefung = time.monotonic() + 5
        while True:
            with self._bedingung:
                if roh is None:
                    self._bedingung.wait_for(lambda: self._neu or self._ende is not None, 1)
                else:
                    rest = self._start + anzahl / BILDRATE - time.monotonic()
                    self._bedingung.wait_for(lambda: self._ende is not None, max(0, rest))
                neu, self._neu = self._neu, None
                ende = self._ende
                letztes = self._letztes
            if neu:
                try:
                    bild = Image.open(io.BytesIO(neu[0])).convert("RGB")
                    bild = umformen(bild, neu[1], neu[2])
                except Exception:
                    bild = None        # beschädigtes Kamerabild: voriges stehen lassen
                if bild:
                    if groesse is None:
                        if bild.width < 2 or bild.height < 2:
                            continue
                        groesse = (bild.width // 2 * 2, bild.height // 2 * 2)
                        self._starte_ffmpeg(groesse, meldungen)
                        self._start = neu[3]
                    roh = _einpassen(bild, groesse).tobytes()
            with self._bedingung:
                # Während des Rechnens oder beim Start von ffmpeg kann gestoppt worden sein; ohne neuen
                # Blick auf das Ende würde das Video um diese Zeit zu lang.
                jetzt, ende = time.monotonic(), self._ende
            if ende is None and jetzt - letztes > OHNE_BILD_ENDE:
                self.hinweis = "Es kam kein Bild mehr, die Aufnahme wurde beendet."
                self.stopp()
                continue
            if ende is None and jetzt > naechste_pruefung:
                naechste_pruefung = jetzt + 5
                if shutil.disk_usage(os.path.dirname(self.pfad)).free < PLATZ_ENDE:
                    self.hinweis = "Der Speicherplatz ist fast voll, die Aufnahme wurde beendet."
                    self.stopp()
                    continue
            if roh is None:
                if ende is not None and self._neu is None:
                    raise AufnahmeFehler("Es kam kein Bild von der Kamera, "
                                         "deshalb wurde kein Video gespeichert.")
                continue
            if ende is None:
                soll = int((jetzt - self._start) * BILDRATE) + 1
            else:
                soll = max(1, round((ende - self._start) * BILDRATE))
            try:
                while anzahl < soll:
                    self._prozess.stdin.write(roh)
                    anzahl += 1
                if ende is not None:
                    self._prozess.stdin.close()
            except OSError:
                self._prozess.wait()
                raise self._ffmpeg_fehler(meldungen) from None
            if ende is not None:
                break
        if self._prozess.wait() != 0:
            raise self._ffmpeg_fehler(meldungen)
