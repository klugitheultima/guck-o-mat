#!/usr/bin/env python3
"""Baut die Pakete.

    python packaging/bauen.py bundle     PyInstaller-Ordner (immer zuerst)
    python packaging/bauen.py deb        Debian/Ubuntu/Mint
    python packaging/bauen.py appimage   andere Linux-Distributionen (appimagetool in $APPIMAGETOOL)
    python packaging/bauen.py windows    Installer (Inno Setup) und portables ZIP
    python packaging/bauen.py macos      .app im ZIP
    python packaging/bauen.py pruefen [PROGRAMM]   Paket prüfen, startet --selbsttest

Zwischenstände liegen in build/, fertige Dateien in dist/ (änderbar über ENDOSKOP_BUILD und
ENDOSKOP_DIST). Voraussetzung: pip install -r requirements.txt -r packaging/requirements-build.txt
"""
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
from importlib import metadata
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
HIER = WURZEL / "packaging"
BAU = Path(os.environ.get("ENDOSKOP_BUILD", WURZEL / "build")).resolve()
DIST = Path(os.environ.get("ENDOSKOP_DIST", WURZEL / "dist")).resolve()
VORBEREITET = BAU / "vorbereitet"
# Bibliotheken, die bewusst vom System kommen (siehe VOM_SYSTEM in endoskop.spec), dazu die X11-Teile
# für Qt. "pruefen" meldet, wenn etwas fehlt.
DEB_DEPENDS = """libstdc++6, libgcc-s1, zlib1g, libexpat1, libgpg-error0, libcom-err2,
 libgl1, libegl1, libopengl0, libdrm2, libfontconfig1, libfreetype6, libdbus-1-3,
 libx11-6, libx11-xcb1, libxcb1, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1,
 libxcb-randr0, libxcb-render0, libxcb-render-util0, libxcb-shape0, libxcb-shm0, libxcb-sync1,
 libxcb-util1, libxcb-xfixes0, libxcb-xkb1, libxkbcommon0, libxkbcommon-x11-0,
 libwayland-client0, libwayland-cursor0, libwayland-egl1"""


def angabe(name, ersatz):
    """Wert aus endoskop/__init__.py; ohne Import, damit keine Abhängigkeit nötig ist."""
    text = (WURZEL / "endoskop" / "__init__.py").read_text(encoding="utf-8")
    treffer = re.search(rf"""^{name}\s*=\s*["']([^"']+)["']""", text, re.M)
    if not treffer:
        print(f"Warnung: endoskop.{name} fehlt, verwende {ersatz}", file=sys.stderr)
    return treffer[1] if treffer else ersatz


def version():
    return angabe("__version__", "0.0.0")


NAME = angabe("NAME", "Guck-O-Mat")  # sichtbarer Name, auch für Programm- und Paketdateien
PAKET = "guck-o-mat"  # Debian-Paket, Befehl, Ordner in /opt, Desktop-Datei
BUNDLE = BAU / "bundle" / NAME
APP = BAU / "bundle" / f"{NAME}.app"


def lauf(*befehl, **kw):
    print("+", *befehl, flush=True)
    return subprocess.run([str(b) for b in befehl], check=True, **kw)


def neu(ordner):
    shutil.rmtree(ordner, ignore_errors=True)
    ordner.mkdir(parents=True)
    return ordner


# ---------------------------------------------------------------- Vorbereitung

def icons():
    """Jede Größe stammt aus einer eigenen Vorlage, 16 und 24 sind vereinfacht gezeichnet."""
    from PIL import Image

    marke = WURZEL / "data/marke"
    bilder = {g: Image.open(marke / f"icon-{g}.png").convert("RGBA")
              for g in (16, 24, 32, 48, 64, 128, 256, 512)}
    bilder[1024] = Image.open(WURZEL / "data/endoskop.png").convert("RGBA")
    for g, bild in bilder.items():
        if bild.size != (g, g):
            sys.exit(f"Symbol für {g} px hat {bild.width}x{bild.height} px")

    ordner = neu(VORBEREITET / "icons")
    for g in bilder:
        if g <= 512:
            shutil.copy(marke / f"icon-{g}.png", ordner / f"{g}.png")
    ico = [g for g in bilder if g <= 256]
    bilder[256].save(VORBEREITET / "endoskop.ico", sizes=[(g, g) for g in ico],
                     append_images=[bilder[g] for g in ico])
    bilder[1024].save(VORBEREITET / "endoskop.icns",
                      append_images=[bilder[g] for g in (32, 64, 128, 256, 512)])


def lizenzen():
    ziel = neu(VORBEREITET / "lizenzen")
    for datei in (HIER / "lizenzen").iterdir():
        shutil.copy(datei, ziel)
    eigene = next((p for p in (WURZEL / "LICENSE", WURZEL / "LICENSE.txt") if p.exists()), None)
    if not eigene:
        sys.exit("LICENSE (MIT) fehlt im Hauptordner")
    shutil.copy(eigene, ziel / "MIT-Guck-O-Mat.txt")

    shutil.copy(WURZEL / "data/schrift/OFL.txt", ziel / "Barlow-OFL.txt")

    for name in ("pillow", "imageio-ffmpeg", "numpy", "opencv-python-headless", "pyinstaller"):
        paket = metadata.distribution(name)
        for datei in paket.files or []:
            teile = Path(str(datei)).parts
            if not teile[0].endswith(".dist-info") or not re.search(r"LICEN[SC]E|COPYING", datei.name):
                continue
            # numpy hat viele gleichnamige Dateien in Unterordnern, deshalb den Pfad in den Namen nehmen
            teile = [t for t in teile[1:-1] if t not in ("licenses", name)] + [Path(datei.name).stem]
            shutil.copy(paket.locate_file(datei), ziel / f"{'-'.join([name, *teile])}.txt")
    for ordner in (sysconfig.get_path("stdlib"), sys.base_prefix):
        python = Path(ordner) / "LICENSE.txt"
        if python.exists():
            shutil.copy(python, ziel / "Python-LICENSE.txt")
            break

    import imageio_ffmpeg
    ausgabe = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-version"],
                             capture_output=True, text=True, check=True).stdout
    commit = re.search(r"-g([0-9a-f]{7,})", ausgabe.splitlines()[0])
    nummer = re.search(r"version n?(\d+(?:\.\d+)+)", ausgabe)
    if commit:
        quelle = f"https://github.com/FFmpeg/FFmpeg/tree/{commit[1]}"
    elif nummer:
        quelle = f"https://ffmpeg.org/releases/ffmpeg-{nummer[1]}.tar.xz"
    else:
        quelle = "https://ffmpeg.org/download.html"
    bauer = {
        "linux": "https://github.com/BtbN/FFmpeg-Builds",
        "win32": "https://www.gyan.dev/ffmpeg/builds/ und https://github.com/GyanD/codexffmpeg",
        "darwin": "https://www.osxexperts.net (Apple Silicon), https://evermeet.cx/ffmpeg/ (Intel)",
    }[sys.platform]
    (ziel / "FFmpeg-Quellen.txt").write_text(
        "Diese Datei betrifft das eigenständige Programm ffmpeg, das als Unterprozess Videos aufnimmt.\n"
        "Die FFmpeg-Bibliotheken von OpenCV sind davon getrennt (LGPL, siehe DRITTANBIETER.md).\n"
        "Lizenz: GNU GPL Version 3 (GPL-3.0.txt), da mit --enable-gpl gebaut.\n\n"
        f"Quelltext dieser Fassung: {quelle}\n"
        f"Herkunft und Bauanleitung der Programmdatei: {bauer}\n"
        "Bezogen über: https://github.com/imageio/imageio-ffmpeg "
        f"({metadata.version('imageio-ffmpeg')}, genaue Herkunft in tools/ffmpeg-sources.json)\n\n"
        + ausgabe, encoding="utf-8")


def versionsinfo(v):
    zahlen = tuple((list(map(int, re.findall(r"\d+", v)))[:4] + [0] * 4)[:4])
    felder = {
        "CompanyName": "Schriimo", "FileDescription": NAME, "FileVersion": v,
        "InternalName": NAME, "LegalCopyright": "MIT-Lizenz",
        "OriginalFilename": f"{NAME}.exe", "ProductName": NAME, "ProductVersion": v}
    werte = ", ".join(f"StringStruct({k!r}, {w!r})" for k, w in felder.items())
    (VORBEREITET / "version.txt").write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={zahlen}, prodvers={zahlen}), kids=["
        f"StringFileInfo([StringTable('040704B0', [{werte}])]), "
        "VarFileInfo([VarStruct('Translation', [1031, 1200])])])\n", encoding="utf-8")


def systemlizenzen(ziel):
    """Copyright-Dateien der Debian-Pakete, aus denen Bibliotheken ins Bundle gelangt sind."""
    liste = VORBEREITET / "systembibliotheken.txt"
    if not liste.exists() or not shutil.which("dpkg"):
        return
    pakete = set()
    for pfad in filter(None, liste.read_text().splitlines()):
        # Seit dem usr-Merge kennt dpkg manche Dateien nur unter /lib, andere nur unter /usr/lib.
        for p in {pfad, str(Path(pfad).resolve())}:
            for q in {p, p.removeprefix("/usr"), "/usr" + p.removeprefix("/usr")}:
                r = subprocess.run(["dpkg", "-S", q], capture_output=True, text=True)
                pakete.update(z.split(":")[0] for z in r.stdout.splitlines())
    ziel.mkdir(exist_ok=True)
    for paket in sorted(pakete):
        datei = Path("/usr/share/doc") / paket / "copyright"
        if datei.exists():
            shutil.copy(datei, ziel / f"{paket}.txt")
    print("Lizenztexte für Systembibliotheken:", len(pakete))


def bundle():
    v = version()
    neu(VORBEREITET)
    icons()
    lizenzen()
    versionsinfo(v)
    neu(BAU / "bundle")
    lauf(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--workpath", BAU / "pyinstaller", "--distpath", BAU / "bundle", HIER / "endoskop.spec",
         env=os.environ | {"ENDOSKOP_VORBEREITET": str(VORBEREITET), "ENDOSKOP_VERSION": v,
                           "ENDOSKOP_NAME": NAME})
    if sys.platform.startswith("linux"):
        systemlizenzen(BUNDLE / "_internal" / "lizenzen" / "systembibliotheken")


# ---------------------------------------------------------------- Pakete

def linux_dateien(wurzel):
    """Startmenüeintrag und Symbole, gleich für .deb und AppImage."""
    anwendungen = wurzel / "usr/share/applications"
    anwendungen.mkdir(parents=True)
    # Der Dateiname muss zu setDesktopFileName("guck-o-mat") passen, sonst fehlt unter Wayland das Symbol.
    shutil.copy(WURZEL / f"data/{PAKET}.desktop", anwendungen)
    for png in (VORBEREITET / "icons").glob("*.png"):
        ziel = wurzel / f"usr/share/icons/hicolor/{png.stem}x{png.stem}/apps"
        ziel.mkdir(parents=True)
        shutil.copy(png, ziel / f"{PAKET}.png")
    vektor = wurzel / "usr/share/icons/hicolor/scalable/apps"
    vektor.mkdir(parents=True)
    shutil.copy(WURZEL / "data/marke/icon.svg", vektor / f"{PAKET}.svg")


def rechte(wurzel):
    """Einheitliche Dateirechte, unabhängig von der umask des Bausystems."""
    for pfad in [wurzel, *wurzel.rglob("*")]:
        if pfad.is_symlink():
            continue
        pfad.chmod(0o755 if pfad.is_dir() or pfad.stat().st_mode & 0o100 else 0o644)


def glibc_bedarf(wurzel):
    """Höchste verlangte glibc-Version aller Programme und Bibliotheken."""
    bedarf = {(2, 34)}  # PySide6-Räder: manylinux_2_34
    for pfad in wurzel.rglob("*"):
        if pfad.is_file() and not pfad.is_symlink():
            inhalt = pfad.read_bytes()
            if inhalt[:4] == b"\x7fELF":
                bedarf |= {(2, int(n)) for n in re.findall(rb"\0GLIBC_2\.(\d+)(?=[.\0])", inhalt)}
    return "%d.%d" % max(bedarf)


def deb():
    v = version()
    wurzel = neu(BAU / "deb")
    shutil.copytree(BUNDLE, wurzel / "opt" / PAKET, symlinks=True)
    (wurzel / "usr/bin").mkdir(parents=True)
    (wurzel / "usr/bin" / PAKET).symlink_to(f"/opt/{PAKET}/{NAME}")
    linux_dateien(wurzel)
    doku = wurzel / "usr/share/doc" / PAKET
    doku.mkdir(parents=True)
    lizenz = (VORBEREITET / "lizenzen/MIT-Guck-O-Mat.txt").read_text(encoding="utf-8")
    dritte = (HIER / "lizenzen/DRITTANBIETER.md").read_text(encoding="utf-8")
    (doku / "copyright").write_text(
        f"{lizenz}\n{'-' * 78}\n\n{dritte}\nAlle Lizenztexte: /opt/{PAKET}/_internal/lizenzen\n",
        encoding="utf-8")

    besitzer = os.environ.get("GITHUB_REPOSITORY_OWNER")
    betreuer = (f"{besitzer} <{besitzer}@users.noreply.github.com>" if besitzer
                else f"{NAME} <noreply@localhost>")
    projekt = os.environ.get("GITHUB_REPOSITORY")
    groesse = sum(p.lstat().st_size for p in wurzel.rglob("*") if p.is_file()) // 1024
    glibc = glibc_bedarf(wurzel)
    (wurzel / "DEBIAN").mkdir()
    (wurzel / "DEBIAN/control").write_text(
        f"Package: {PAKET}\n"
        f"Version: {v.replace('-', '~')}\n"
        "Section: video\nPriority: optional\nArchitecture: amd64\n"
        f"Maintainer: {betreuer}\n"
        + (f"Homepage: https://github.com/{projekt}\n" if projekt else "")
        + f"Installed-Size: {groesse}\n"
        f"Depends: libc6 (>= {glibc}), {DEB_DEPENDS}\n"
        "Recommends: network-manager\n"
        "Description: Betrachter für WLAN-Endoskope\n"
        " Zeigt das Bild von WLAN-Endoskopen (zum Beispiel KS Tools 550.7560),\n"
        " nimmt Fotos und Videos auf. Ohne Werbung, Telemetrie und Internetzugriff.\n",
        encoding="utf-8")
    rechte(wurzel)
    DIST.mkdir(parents=True, exist_ok=True)
    lauf("dpkg-deb", "--root-owner-group", "-Zxz", "--build", wurzel, DIST / f"{PAKET}_{v}_amd64.deb")


def appimage():
    v = version()
    werkzeug = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not werkzeug:
        sys.exit("appimagetool fehlt, Pfad in APPIMAGETOOL angeben")
    wurzel = neu(BAU / "AppDir")
    shutil.copytree(BUNDLE, wurzel / "opt" / PAKET, symlinks=True)
    linux_dateien(wurzel)
    (wurzel / "AppRun").symlink_to(f"opt/{PAKET}/{NAME}")
    shutil.copy(wurzel / f"usr/share/applications/{PAKET}.desktop", wurzel)
    shutil.copy(VORBEREITET / "icons/256.png", wurzel / f"{PAKET}.png")
    (wurzel / ".DirIcon").symlink_to(f"{PAKET}.png")
    rechte(wurzel)
    DIST.mkdir(parents=True, exist_ok=True)
    laufzeit = os.environ.get("APPIMAGE_RUNTIME")  # sonst lädt appimagetool sie selbst
    # extract-and-run: läuft auch ohne FUSE, etwa in der CI
    lauf(werkzeug, "--no-appstream", *(["--runtime-file", laufzeit] if laufzeit else []),
         wurzel, DIST / f"{NAME}-{v}-x86_64.AppImage",
         env=os.environ | {"ARCH": "x86_64", "APPIMAGE_EXTRACT_AND_RUN": "1"})


def windows():
    v = version()
    DIST.mkdir(parents=True, exist_ok=True)
    name = f"{NAME}-{v}-windows-x64"
    portabel = neu(BAU / "portabel") / NAME
    shutil.copytree(BUNDLE, portabel)
    shutil.make_archive(str(DIST / f"{name}-portabel"), "zip", portabel.parent, portabel.name)
    iscc = os.environ.get("ISCC") or shutil.which("ISCC") or next(
        (p for u in ("ProgramFiles(x86)", "ProgramFiles")
         if (p := Path(os.environ.get(u, "")) / "Inno Setup 6/ISCC.exe").exists()), None)
    if not iscc:
        sys.exit("Inno Setup 6 fehlt")
    lauf(iscc, f"/DAppVersion={v}", f"/DName={NAME}", f"/DBundle={BUNDLE}", f"/DAusgabe={DIST}",
         f"/DDateiname={name}-setup", f"/DIcon={VORBEREITET / 'endoskop.ico'}",
         HIER / "windows/endoskop.iss")


def macos():
    DIST.mkdir(parents=True, exist_ok=True)
    # ditto erhält Symlinks und Signatur, shutil.make_archive nicht
    ziel = DIST / f"{NAME}-{version()}-macos-{platform.machine()}.zip"
    lauf("codesign", "--verify", "--deep", APP)
    lauf("ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", APP, ziel)


# ---------------------------------------------------------------- Prüfung

def pruefen(programm=None):
    if programm:
        programm = Path(programm).resolve()
    elif sys.platform == "darwin":
        programm = APP / "Contents/MacOS" / NAME
    else:
        programm = BUNDLE / (f"{NAME}.exe" if sys.platform == "win32" else NAME)
    fehler = []

    if programm.suffix != ".AppImage":
        innen = (programm.parent.parent / "Resources" if sys.platform == "darwin"
                 else programm.parent / "_internal")
        for name in ("MIT-Guck-O-Mat", "LGPL-3.0", "LGPL-2.1", "GPL-3.0", "Barlow-OFL", "FFmpeg-Quellen", "pillow-LICENSE", "numpy-LICENSE",
                     "opencv-python-headless-LICENSE", "opencv-python-headless-LICENSE-3RD-PARTY"):
            if not (innen / "lizenzen" / f"{name}.txt").exists():
                fehler.append(f"Lizenztext fehlt: {name}")
        if not any((innen / "data").rglob("*.png")):
            fehler.append("data/ fehlt im Paket")
        ordner = programm.parent.parent if sys.platform == "darwin" else innen
        # Mit Ordner suchen: Windows unterscheidet keine Großschreibung und fände FFmpeg-Quellen.txt.
        ffmpeg = [p for p in ordner.rglob("imageio_ffmpeg/binaries/ffmpeg-*") if p.is_file()]
        if not ffmpeg:
            fehler.append("ffmpeg fehlt im Paket")
        else:
            subprocess.run([str(ffmpeg[0]), "-version"], check=True, stdout=subprocess.DEVNULL, timeout=60)
        # OpenCV braucht seine eigenen FFmpeg-Bibliotheken zum Abspielen und meldet ihr Fehlen nicht.
        muster = {"win32": "cv2/opencv_videoio_ffmpeg*.dll", "darwin": "libavcodec*.dylib"}.get(
            sys.platform, "opencv_python_headless.libs/libavcodec*")
        if not any(ordner.rglob(muster)):
            fehler.append("FFmpeg-Bibliotheken von OpenCV fehlen im Paket")
        if sys.platform.startswith("linux"):
            for so in innen.rglob("*.so*"):
                r = subprocess.run(["ldd", str(so)], capture_output=True, text=True,
                                   env=os.environ | {"LD_LIBRARY_PATH": str(innen)})
                fehler += [f"{so.relative_to(innen)}: {z.strip()}"
                           for z in r.stdout.splitlines() if "not found" in z]

    umgebung = {"QT_QPA_PLATFORM": "offscreen"} | os.environ
    print("+", programm, "--selbsttest", flush=True)
    try:
        r = subprocess.run([str(programm), "--selbsttest"], env=umgebung, timeout=180,
                           cwd=programm.parent, stdin=subprocess.DEVNULL, capture_output=True)
        for strom in (r.stdout, r.stderr):
            print(strom.decode("utf-8", "replace").encode("ascii", "replace").decode(), end="")
        if r.returncode:
            fehler.append(f"Selbsttest endete mit Code {r.returncode}")
    except subprocess.TimeoutExpired:
        fehler.append("Selbsttest nach 180 s abgebrochen (Fehlerdialog offen?)")
    if fehler:
        sys.exit("FEHLER:\n  " + "\n  ".join(fehler))
    print("Paket in Ordnung:", programm)


BEFEHLE = {f.__name__: f for f in (bundle, deb, appimage, windows, macos, pruefen)}
BEFEHLE["version"] = lambda: print(version())

if __name__ == "__main__":
    for strom in (sys.stdout, sys.stderr):
        strom.reconfigure(errors="replace")
    if len(sys.argv) < 2 or sys.argv[1] not in BEFEHLE:
        sys.exit(__doc__)
    BEFEHLE[sys.argv[1]](*sys.argv[2:])
