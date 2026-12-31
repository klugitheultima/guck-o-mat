# PyInstaller-Spec, wird über packaging/bauen.py aufgerufen (setzt Icon- und Lizenzordner).
import os
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

WURZEL = Path(SPECPATH).parent
VORBEREITET = Path(os.environ["ENDOSKOP_VORBEREITET"])  # Icons, Lizenzen, Versionsinfo
VERSION = os.environ["ENDOSKOP_VERSION"]
LINUX = sys.platform.startswith("linux")
MAC = sys.platform == "darwin"

sys.path.insert(0, str(WURZEL))

UNGENUTZT = [
    "PySide6." + m for m in (
        "QtQml", "QtQuick", "QtQuick3D", "QtQuickControls2", "QtQuickWidgets", "QtQuickTest",
        "QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick", "QtWebChannel", "QtWebSockets",
        "QtPdf", "QtPdfWidgets", "QtCharts", "QtDataVisualization", "QtGraphs", "QtSql", "QtTest",
        "QtDesigner", "QtHelp", "QtUiTools", "QtXml", "QtBluetooth", "QtNfc", "QtSensors",
        "QtSerialPort", "QtSerialBus", "QtPositioning", "QtLocation", "QtScxml", "QtStateMachine",
        "QtRemoteObjects", "QtSpatialAudio", "QtTextToSpeech", "QtHttpServer", "QtConcurrent",
        "Qt3DCore", "Qt3DRender", "Qt3DInput", "Qt3DLogic", "Qt3DAnimation", "Qt3DExtras",
    )
] + ["tkinter", "PIL.ImageTk", "PIL.ImageQt", "numpy", "setuptools", "pip"]

a = Analysis(
    [str(WURZEL / "packaging" / "start.py")],
    pathex=[str(WURZEL)],
    datas=[
        (str(WURZEL / "data"), "data"),
        (str(VORBEREITET / "lizenzen"), "lizenzen"),
    ],
    hiddenimports=collect_submodules("endoskop") + ["endoskop.diagnose", "imageio_ffmpeg"],
    excludes=UNGENUTZT,
)

# Die Qt-Hooks nehmen Plugins mit, die hier niemand braucht (Bildschirmtastatur, eingebettete
# Geräte, GTK-Thema, Netzwerk). Sie ziehen QML und halbe Desktop-Bibliotheken nach.
WEG = re.compile(
    r"(plugins/(platforminputcontexts/.*virtualkeyboard|platformthemes/.*gtk3|egldeviceintegrations/"
    r"|platforms/.*(eglfs|linuxfb|minimal|vnc|vkkhr|direct2d)|generic/|sqldrivers/|qmltooling/|networkinformation/|tls/"
    r"|wayland-graphics-integration-server/|imageformats/.*(pdf|tga|wbmp|icns|tiff))"
    r"|/qml/|Qt6?(VirtualKeyboard|Pdf|Labs|EglFS|WaylandCompositor|WaylandEglCompositor|WebEngine|3D"
    r"|Charts|Graphs|DataVisualization|MultimediaQuick|Quick3D|QuickControls|QuickTemplates)"
    r"|opengl32sw)"
)
# Nur unter Linux ist das FFmpeg-Plugin von QtMultimedia gegen Qml und Quick gelinkt.
QML = re.compile(r"/(lib)?Qt6?(Qml|Quick)")
# Müssen vom Zielsystem kommen, sonst passen sie nicht zu dessen glibc, Grafiktreiber oder
# Schriftkonfiguration (Auswahl aus der excludelist des AppImage-Projekts).
VOM_SYSTEM = re.compile(
    r"^lib(stdc\+\+|gcc_s|mvec|X11|X11-xcb|fontconfig|freetype|expat|z|gpg-error|com_err)\.so\.\d+$")
UEBERSETZUNG = re.compile(r"/translations/(?!qt(base)?_(de|en)\.qm)")


def behalten(eintrag):
    ziel = "/" + eintrag[0].replace("\\", "/")
    if LINUX and VOM_SYSTEM.match(eintrag[0]):
        return False
    if not LINUX and QML.search(ziel):
        return False
    return not (WEG.search(ziel) or UEBERSETZUNG.search(ziel))


a.binaries = [e for e in a.binaries if behalten(e)]
a.datas = [e for e in a.datas if behalten(e)]

# Bibliotheken entfernen, die nur die gestrichenen Plugins brauchten (GTK und Verwandte).
if LINUX:
    from PyInstaller.depend.bindepend import get_imports

    nach_name = {}
    for e in a.binaries:
        nach_name.setdefault(os.path.basename(e[0]), []).append(e)

    def ist_wurzel(e):
        """Alles außer reinen Bibliotheken: Python-Module, Qt-Plugins, libpython, ffmpeg."""
        name = "/" + e[0]
        return (e[2] == "EXTENSION" or "/plugins/" in name or "/libpython" in name
                or ".so" not in name or ("/" in e[0] and "/Qt/lib/" not in name))

    offen = [e for e in a.binaries if ist_wurzel(e)]
    benoetigt = {e[0] for e in offen}
    while offen:
        eintrag = offen.pop()
        if eintrag[2] == "SYMLINK":
            continue
        for name, _ in get_imports(eintrag[1]):
            for e in nach_name.get(os.path.basename(name), []):
                if e[0] not in benoetigt:
                    benoetigt.add(e[0])
                    offen.append(e)
    a.binaries = [e for e in a.binaries if e[0] in benoetigt]
    ziele = {e[0] for e in a.binaries}
    a.datas = [e for e in a.datas if e[2] != "SYMLINK" or ".so" not in e[0]
               or os.path.normpath(os.path.join(os.path.dirname(e[0]), e[1])) in ziele]
    # Für die Lizenztexte der Bibliotheken, die vom Bausystem stammen.
    (VORBEREITET / "systembibliotheken.txt").write_text(
        "\n".join(e[1] for e in a.binaries if e[1].startswith(("/usr/lib/", "/lib/"))))

pyz = PYZ(a.pure)
icon = VORBEREITET / ("endoskop.icns" if MAC else "endoskop.ico")
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Endoskop",
    console=False,
    upx=False,
    icon=None if LINUX else str(icon),
    version=str(VORBEREITET / "version.txt") if sys.platform == "win32" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="Endoskop")

if MAC:
    BUNDLE(
        coll,
        name="Endoskop.app",
        icon=str(icon),
        bundle_identifier="io.github.freies-endoskop",
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": "Endoskop",
            "CFBundleDevelopmentRegion": "de",
            "LSMinimumSystemVersion": "14.0",
            "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription":
                "Das Programm empfängt das Kamerabild des Endoskops über das lokale WLAN.",
        },
    )
