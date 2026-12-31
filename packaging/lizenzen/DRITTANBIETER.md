# Lizenzen der mitgelieferten Software

Guck-O-Mat selbst steht unter der MIT-Lizenz (MIT-Guck-O-Mat.txt).

**Ausnahme:** Die Logos von Guck-O-Mat und Schriimo samt Programmsymbol (`data/marke/`, `data/endoskop.png`,
`data/endoskop.svg`, `data/schriimo.svg`) stehen nicht unter der MIT-Lizenz. Alle Rechte daran bleiben beim
Inhaber. Wer eine veränderte Fassung des Programms verbreitet, muss sie entfernen oder ersetzen.
Die Schriftzüge beruhen auf den Schriften Dela Gothic One und Jost (beide SIL Open Font License 1.1). Sie sind
nur als Pfade enthalten, die Schriftdateien selbst werden nicht mitgeliefert.

Die Pakete enthalten außerdem folgende, unveränderte Software:

| Software | Lizenz | Text | Quelltext |
|---|---|---|---|
| Qt 6 und PySide6/Shiboken6 | LGPL Version 3 | LGPL-3.0.txt, GPL-3.0.txt | https://download.qt.io/official_releases/qt/ und https://download.qt.io/official_releases/QtForPython/ |
| OpenCV (opencv-python-headless) samt eingebauter Bibliotheken | Apache 2.0, Paket MIT | opencv-python-headless-LICENSE.txt, opencv-python-headless-LICENSE-3RD-PARTY.txt | https://github.com/opencv/opencv, https://github.com/opencv/opencv-python |
| FFmpeg-Bibliotheken von OpenCV (libavcodec, libavformat, libavutil, libswscale und weitere) | LGPL Version 2.1 oder neuer | LGPL-2.1.txt | https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz, Bauweise unter https://github.com/opencv/opencv-python und https://github.com/opencv/opencv_3rdparty |
| NumPy | BSD-3-Clause, Teile unter weiteren freien Lizenzen | numpy-LICENSE.txt und numpy-*.txt | https://github.com/numpy/numpy |
| OpenBLAS (in NumPy und OpenCV) | BSD-3-Clause | numpy-LICENSE.txt | https://github.com/OpenMathLib/OpenBLAS |
| libgfortran und libquadmath (Linux) | GPL Version 3 mit GCC Runtime Library Exception, libquadmath LGPL Version 2.1 | GPL-3.0.txt, LGPL-2.1.txt, numpy-LICENSE.txt | https://gcc.gnu.org |
| Schrift Barlow | SIL Open Font License 1.1 | Barlow-OFL.txt | https://github.com/jpt/barlow |
| FFmpeg, eigenständiges Programm | GPL Version 3 | GPL-3.0.txt, FFmpeg-Quellen.txt | siehe FFmpeg-Quellen.txt |
| Pillow | MIT-CMU | pillow-LICENSE.txt | https://github.com/python-pillow/Pillow |
| imageio-ffmpeg | BSD-2-Clause | imageio-ffmpeg-LICENSE.txt | https://github.com/imageio/imageio-ffmpeg |
| Python | PSF-Lizenz | Python-LICENSE.txt | https://www.python.org/downloads/source/ |
| PyInstaller (Startprogramm) | GPL Version 2 mit Ausnahme für gebaute Programme | pyinstaller-COPYING.txt | https://github.com/pyinstaller/pyinstaller |

Linux-Pakete enthalten zusätzlich einige Systembibliotheken aus Ubuntu. Ihre Lizenztexte liegen im
Ordner `systembibliotheken`, die Quelltexte unter https://packages.ubuntu.com.

## Qt und FFmpeg-Bibliotheken austauschen (LGPL)

Qt und PySide6 liegen als eigene, dynamisch gebundene Bibliotheken im Ordner `_internal/PySide6`, die
FFmpeg-Bibliotheken von OpenCV in `_internal/cv2` oder `_internal/opencv_python_headless.libs`. Sie dürfen durch eine eigene, kompatible Fassung ersetzt werden. Unter macOS liegen sie in
`Guck-O-Mat.app/Contents/Frameworks/PySide6`; danach neu signieren:
`codesign --force --deep --sign - Guck-O-Mat.app`. Ein AppImage lässt sich mit `--appimage-extract`
entpacken. Rückentwicklung zur Fehlersuche an solchen Änderungen ist erlaubt.

Das Programm ffmpeg ist getrennt und wird nur als Unterprozess gestartet. Es steht nicht unter der
MIT-Lizenz.
