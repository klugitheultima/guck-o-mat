"""Start: python3 -m endoskop"""
import argparse
import os
import sys

from . import NAME


def main():
    # Windows-Programme ohne Konsole haben weder stdout noch stderr.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    # PyInstaller verbiegt den Bibliothekspfad; Videoplayer und nmcli brauchen den echten.
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if original:
            os.environ["LD_LIBRARY_PATH"] = original

    parser = argparse.ArgumentParser(prog="endoskop", description=f"{NAME}: Bild eines WLAN-Endoskops anzeigen")
    parser.add_argument("--test", action="store_true", help="Testbild statt Kamera, WLAN bleibt unverändert")
    parser.add_argument("--ip", help="Adresse der Kamera, falls sie nicht gefunden wird")
    parser.add_argument("--protokoll", help="Kameraprotokoll fest vorgeben")
    parser.add_argument("--selbsttest", action="store_true",
                        help="Testbild, Foto, Video und Abspielen prüfen, Rückgabewert 0 oder 1")
    parser.add_argument("--diagnose", action="store_true",
                        help="Bericht über eine unbekannte Kamera erstellen")
    argumente = parser.parse_args()
    if argumente.selbsttest:
        from .selbsttest import selbsttest
        return selbsttest()
    if argumente.diagnose:
        from .diagnosefenster import diagnose_zeigen
        return diagnose_zeigen(argumente.ip)
    from .app import starten
    return starten(argumente)


if __name__ == "__main__":
    sys.exit(main())
