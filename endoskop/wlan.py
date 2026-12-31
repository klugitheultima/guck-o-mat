"""WLAN-Steuerung: Linux über nmcli, Windows über netsh, macOS nur von Hand.

Verändert wird immer nur das eigene Profil (Name beginnt mit PROFIL).

Linux: Das Profil verbindet nie von selbst und setzt nie eine Standardroute; Waechter holt das WLAN zurück.

Windows, laut Microsoft-Dokumentation (WLANProfile, WlanSetProfile, netsh wlan, Windows Connection Manager):
- connectionMode "auto" verbindet, sobald das Netz in Reichweite ist. autoSwitch "false" verhindert den
  Wechsel zu einem bevorzugten Netz, solange verbunden ist; bei "manual" wäre es wirkungslos.
- Ein neu angelegtes Profil steht oben in der Liste, ein überschriebenes behält seinen Platz. Darum wird das
  eigene Profil gelöscht und neu angelegt. Von "netsh wlan set profileorder" rät Microsoft ab, und bei
  Profilen für alle Benutzer braucht es Administratorrechte.
- Von Hand in dieser Sitzung verbundene Netze behält Windows bei. Trennt der Benutzer ein Netz, verbindet
  Windows es nicht mehr von selbst; darum wird zurück direkt gewechselt statt erst getrennt.
Annahmen, nicht dokumentiert und nicht auf echtem Windows geprüft:
- "netsh wlan connect" zählt als Verbindung von Hand.
- Windows kann ein Netz ohne Internet trotzdem verlassen. Dann greift Waechter ein.
- "netsh wlan show networks" kann bei bestehender Verbindung veraltet sein. Darum versucht es Waechter dort
  auch, wenn die Kamera nicht in der Liste steht.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from xml.sax.saxutils import escape

STANDARD_SSID = "KSTOOLS CAM"       # Anfang des Namens, z. B. "KSTOOLS CAM-1234"
STANDARD_PASSWORT = "12345678"
PROFIL = "Endoskop-Betrachter "
KAMERA_NAMEN = ("kstools", "ks tools", "inskam", "ypc", "itimo", "enjoy-", "jeshome-", "air-es", "depstech")
VON_HAND = ("Bitte die Kamera einschalten, in den WLAN-Einstellungen des Computers das Netz "
            f"„{STANDARD_SSID}…“ wählen (Passwort {STANDARD_PASSWORT}) und dann erneut verbinden.")


class WlanFehler(Exception):
    """Verständliche Meldung für die Oberfläche."""


def _ausfuehren(befehl, frist=15):
    """-> (Rückgabewert, Ausgabe, Fehlerausgabe)"""
    extra = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
    try:
        lauf = subprocess.run(befehl, stdin=subprocess.DEVNULL, capture_output=True, timeout=frist,
                              env={**os.environ, "LC_ALL": "C"}, **extra)
    except FileNotFoundError:
        raise WlanFehler(f"„{befehl[0]}“ wurde nicht gefunden. {VON_HAND}") from None
    except subprocess.TimeoutExpired:
        raise WlanFehler("Die WLAN-Steuerung antwortet nicht. Bitte erneut versuchen.") from None
    except OSError as fehler:
        raise WlanFehler(f"Die WLAN-Steuerung lässt sich nicht starten: {fehler.strerror}. {VON_HAND}") from None
    kodierung = "oem" if sys.platform == "win32" else "utf-8"
    return lauf.returncode, lauf.stdout.decode(kodierung, "replace"), lauf.stderr.decode(kodierung, "replace")


def ist_kamera_ssid(ssid):
    return ssid.lower().startswith(KAMERA_NAMEN)


def _passt(ssid, wunsch):
    return ssid.startswith(wunsch) if wunsch == STANDARD_SSID else ssid == wunsch


def _sortiert(paare):
    staerkste = {}
    for ssid, signal in paare:
        if ssid:
            staerkste[ssid] = max(signal, staerkste.get(ssid, 0))
    return sorted(staerkste.items(), key=lambda paar: -paar[1])


# --- Linux ------------------------------------------------------------------------------

def _felder(zeile):
    """Zerlegt eine Zeile von nmcli -t; ':' und '\\' in Werten sind mit '\\' geschützt."""
    felder, aktuell, zeichen = [], "", iter(zeile)
    for z in zeichen:
        if z == "\\":
            aktuell += next(zeichen, "")
        elif z == ":":
            felder.append(aktuell)
            aktuell = ""
        else:
            aktuell += z
    return [*felder, aktuell]


class _Abbrechbar:
    """Nach stopp.set() wird kein weiterer Befehl mehr begonnen."""

    def __init__(self, stopp=None):
        self.stopp = stopp

    def _pruefen(self):
        if self.stopp and self.stopp.is_set():
            raise WlanFehler("Abgebrochen.")


def _kabel(routen):
    """[(metrik, "ethernet" | "wifi" | anderes)]: Die beste Route über echte Hardware entscheidet."""
    bekannt = sorted((metrik, art) for metrik, art in routen if art in ("ethernet", "wifi"))
    if bekannt:
        return bekannt[0][1] == "ethernet"
    return None if routen else False


def _proc_wireless():
    try:
        with open("/proc/net/wireless", encoding="ascii", errors="replace") as datei:
            return datei.read()
    except OSError:
        return ""


def proc_signale(text):
    """{gerät: 0..100}; -90 dBm = 0, -50 dBm = 100. Pegel, die kein dBm sein können, fehlen."""
    signale = {}
    for geraet, pegel in re.findall(r"^\s*(\S+):\s+\S+\s+\S+\s+(-?\d+)", text, re.M):
        if -110 <= int(pegel) < 0:
            signale[geraet] = max(0, min(100, round((int(pegel) + 90) * 2.5)))
    return signale


class _Linux(_Abbrechbar):
    sicht_verlaesslich = True

    def _nmcli(self, *argumente, frist=15):
        self._pruefen()
        return _ausfuehren(["nmcli", *argumente], frist)

    def _tabelle(self, spalten, *argumente, frist=15):
        code, aus, _ = self._nmcli("-t", "-f", spalten, *argumente, frist=frist)
        if code:
            raise WlanFehler("Der NetworkManager antwortet nicht. Ist er gestartet?")
        breite = spalten.count(",") + 1
        return [f for f in map(_felder, aus.splitlines()) if len(f) == breite]

    def interface(self):
        geraete = [(name, zustand) for name, art, zustand in self._tabelle("DEVICE,TYPE,STATE", "device")
                   if art == "wifi" and zustand not in ("unmanaged", "unavailable")]
        geraete.sort(key=lambda g: not g[1].startswith("connected"))
        return geraete[0][0] if geraete else None

    def _aktiv(self):
        """(uuid, profilname, gerät) der aktiven WLAN-Verbindung oder None"""
        geraet = self.interface()
        for uuid, art, name_geraet, name in self._tabelle("UUID,TYPE,DEVICE,NAME", "connection", "show", "--active"):
            if art == "802-11-wireless" and name_geraet == geraet:
                return uuid, name, geraet
        return None

    def aktive_verbindung(self):
        aktiv = self._aktiv()
        return aktiv[0] if aktiv else None

    def _ssid(self, uuid):
        code, aus, _ = self._nmcli("-g", "802-11-wireless.ssid", "connection", "show", "uuid", uuid)
        return ":".join(_felder(aus.rstrip("\n"))) if code == 0 else None

    def aktive_ssid(self):
        aktiv = self._aktiv()
        return self._ssid(aktiv[0]) if aktiv else None

    def gateway(self, geraet):
        # Mit never-default steht der Gateway nur noch in den DHCP-Optionen.
        code, aus, _ = self._nmcli("-t", "-f", "IP4,DHCP4", "device", "show", geraet)
        if code:
            return None
        for muster in (r"^IP4\.GATEWAY:([\d.]+)$", r"^DHCP4\.OPTION\[\d+\]:routers = ([\d.]+)",
                       r"^DHCP4\.OPTION\[\d+\]:dhcp_server_identifier = ([\d.]+)"):
            treffer = re.search(muster, aus, re.M)
            if treffer:
                return treffer[1]
        return None

    def netze(self, neu=False):
        geraet = self._geraet()
        zeilen = self._tabelle("SSID,SIGNAL", "device", "wifi", "list", "ifname", geraet,
                               "--rescan", "yes" if neu else "auto", frist=25)
        return _sortiert((ssid, int(signal or 0)) for ssid, signal in zeilen)

    def _geraet(self):
        geraet = self.interface()
        if not geraet:
            raise WlanFehler("Kein WLAN-Gerät gefunden. Ist das WLAN eingeschaltet?")
        return geraet

    def _eigene(self):
        return [(uuid, name) for uuid, art, name in self._tabelle("UUID,TYPE,NAME", "connection", "show")
                if art == "802-11-wireless" and name.startswith(PROFIL)]

    def _profil(self, ssid, passwort, geraet):
        """Legt das eigene Profil an oder aktualisiert es -> UUID"""
        name = PROFIL + ssid
        einstellungen = [
            "connection.interface-name", geraet, "connection.autoconnect", "no",
            "802-11-wireless.ssid", ssid, "802-11-wireless.powersave", "2",
            "ipv4.method", "auto", "ipv4.never-default", "yes", "ipv4.ignore-auto-dns", "yes",
            "ipv4.ignore-auto-routes", "yes", "ipv4.dhcp-timeout", "20",
            "ipv6.method", "disabled", "ipv6.never-default", "yes"]
        if passwort:
            einstellungen += ["802-11-wireless-security.key-mgmt", "wpa-psk",
                              "802-11-wireless-security.psk", passwort]
        vorhanden = [uuid for uuid, n in self._eigene() if n == name]
        if vorhanden and passwort:
            code, _, _ = self._nmcli("connection", "modify", "uuid", vorhanden[0], *einstellungen)
        else:
            for uuid in vorhanden:
                self._nmcli("connection", "delete", "uuid", uuid)
            code, _, _ = self._nmcli("connection", "add", "type", "wifi", "con-name", name, "ifname", geraet,
                                     "ssid", ssid, *einstellungen)
            vorhanden = [uuid for uuid, n in self._eigene() if n == name]
        if code or not vorhanden:
            raise WlanFehler("Das WLAN-Profil für die Kamera konnte nicht angelegt werden. " + VON_HAND)
        return vorhanden[0]

    def verbinden(self, ssid, passwort):
        geraet = self._geraet()
        uuid = self._profil(ssid, passwort, geraet)
        code, _, fehler = self._nmcli("-w", "30", "connection", "up", "uuid", uuid, "ifname", geraet, frist=40)
        if code:
            if "ecrets" in fehler or "802-1x" in fehler:
                raise WlanFehler("Das WLAN-Passwort der Kamera stimmt nicht.")
            raise WlanFehler("Die Verbindung zum Kamera-WLAN ist fehlgeschlagen. "
                             "Kamera näher heranholen, aus- und einschalten und erneut versuchen.")
        return geraet

    def lage(self, passt):
        """-> ("kamera" | "verbindet" | "fremd" | "getrennt", SSID der Kamera)"""
        zustand = "getrennt"
        for uuid, art, stand, name in self._tabelle("UUID,TYPE,STATE,NAME", "connection", "show", "--active"):
            if art != "802-11-wireless":
                continue
            ssid = name[len(PROFIL):] if name.startswith(PROFIL) else self._ssid(uuid) or ""
            if passt(ssid):
                return ("kamera" if stand == "activated" else "verbindet"), ssid
            zustand = "fremd"
        return zustand, None

    def suchen(self):
        self._nmcli("device", "wifi", "rescan")

    def sichtbare(self):
        return _sortiert((ssid, int(signal or 0)) for ssid, signal in
                         self._tabelle("SSID,SIGNAL", "device", "wifi", "list", "--rescan", "no"))

    def signalstaerke(self, geraet):
        signale = proc_signale(_proc_wireless())
        if geraet is None and len(signale) > 1:
            geraet = self.interface()
        wert = signale.get(geraet) if geraet else next(iter(signale.values()), None)
        if wert is not None:
            return wert
        auswahl = ["ifname", geraet] if geraet else []
        for aktiv, signal in self._tabelle("ACTIVE,SIGNAL", "device", "wifi", "list", *auswahl, "--rescan", "no"):
            if aktiv == "yes" and signal.isdigit():
                return min(100, int(signal))
        return None

    def beitreten(self, ssid, passwort):
        """Stößt die Verbindung nur an, damit Waechter.stop() nie lange warten muss."""
        geraet = self._geraet()
        uuid = self._profil(ssid, passwort, geraet)
        self._nmcli("-w", "0", "connection", "up", "uuid", uuid, "ifname", geraet)

    def in_benutzung(self):
        aktiv = [zeile[1] for zeile in self._tabelle("TYPE,NAME", "connection", "show", "--active")]
        return any(name.startswith(PROFIL) for name in aktiv) or self.lage(ist_kamera_ssid)[1] is not None

    def abbrechen(self):
        for uuid, stand, name in self._tabelle("UUID,STATE,NAME", "connection", "show", "--active"):
            if name.startswith(PROFIL) and stand == "activating":
                self._nmcli("-w", "5", "connection", "down", "uuid", uuid)

    def aufraeumen(self):
        for uuid, _ in self._eigene():
            self._nmcli("connection", "delete", "uuid", uuid)

    def internet_ueber_kabel(self):
        self._pruefen()
        code, aus, _ = _ausfuehren(["ip", "-j", "-4", "route", "show", "default"], 5)
        if code:
            return None
        arten = {zeile[0]: zeile[1] for zeile in self._tabelle("DEVICE,TYPE", "device")}
        routen = [r for r in json.loads(aus or "[]") if "linkdown" not in r.get("flags", ())]
        return _kabel([(r.get("metric", 0), arten.get(r.get("dev"))) for r in routen])

    def trennen(self, vorherige, warten=True):
        aktiv = self._aktiv()
        if aktiv:
            uuid, name, _ = aktiv
            if uuid == vorherige or not (name.startswith(PROFIL) or ist_kamera_ssid(self._ssid(uuid) or "")):
                return
            self._nmcli("-w", "10", "connection", "down", "uuid", uuid)
        if vorherige:
            code, _, _ = self._nmcli("-w", "30" if warten else "0", "connection", "up", "uuid", vorherige,
                                     frist=40)
            if code:
                raise WlanFehler("Das vorherige WLAN konnte nicht wiederhergestellt werden. "
                                 "Bitte in den WLAN-Einstellungen von Hand verbinden.")


# --- Windows ------------------------------------------------------------------------------

_PROFIL_XML = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
<name>{name}</name>
<SSIDConfig><SSID><name>{ssid}</name></SSID></SSIDConfig>
<connectionType>ESS</connectionType>
<connectionMode>auto</connectionMode>
<autoSwitch>false</autoSwitch>
<MSM><security>{sicherheit}</security></MSM>
</WLANProfile>
"""
_OFFEN = ("<authEncryption><authentication>open</authentication><encryption>none</encryption>"
          "<useOneX>false</useOneX></authEncryption>")
_WPA2 = ("<authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption>"
         "<useOneX>false</useOneX></authEncryption><sharedKey><keyType>passPhrase</keyType>"
         "<protected>false</protected><keyMaterial>{passwort}</keyMaterial></sharedKey>")
_GUID = re.compile(r"\{?[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}?$")


def profil_xml(name, ssid, passwort):
    sicherheit = _WPA2.format(passwort=escape(passwort)) if passwort else _OFFEN
    return _PROFIL_XML.format(name=escape(name), ssid=escape(ssid), sicherheit=sicherheit)


def _netsh_bloecke(text):
    """[(name, ssid oder None, stelle des Signals oder None, paare)]; stützt sich nur auf Werte,
    nicht auf übersetzte Namen."""
    paare = [(t[1], t[2].strip()) for t in (re.match(r"\s+(.+?)\s*:\s(.*)$", z) for z in text.splitlines()) if t]
    stellen = [i for i, (_, wert) in enumerate(paare) if _GUID.match(wert) and i >= 2]
    ergebnis = []
    for nr, stelle in enumerate(stellen):
        ende = stellen[nr + 1] - 2 if nr + 1 < len(stellen) else len(paare)
        block = paare[stelle:ende]
        ssid = next((wert for schluessel, wert in block if schluessel == "SSID"), None)
        signal = next((i for i, (_, wert) in enumerate(block) if re.fullmatch(r"\d+\s?%", wert)), None)
        ergebnis.append((paare[stelle - 2][1], ssid, signal, block))
    return ergebnis


def netsh_schnittstellen(text):
    """[(name, ssid oder None, profil oder None)]"""
    ergebnis = []
    for name, ssid, signal, block in _netsh_bloecke(text):
        profil = None
        if ssid and signal is not None:     # nach dem Signal folgt evtl. "Rssi : -45", dann das Profil
            profil = next((wert for _, wert in block[signal + 1:] if wert and not re.fullmatch(r"-\d+", wert)), None)
        ergebnis.append((name, ssid, (profil or ssid) if ssid else None))
    return ergebnis


def netsh_signal(text, geraet=None):
    for name, ssid, signal, block in _netsh_bloecke(text):
        if ssid and signal is not None and geraet in (None, name):
            return min(100, int(block[signal][1].rstrip("% ")))
    return None


def netsh_netze(text):
    paare, ssid = [], None
    for zeile in text.splitlines():
        treffer = re.match(r"SSID \d+\s*:\s?(.*)$", zeile)
        if treffer:
            ssid = treffer[1].strip()
            paare.append((ssid, 0))
            continue
        treffer = re.match(r"\s+.+?:\s*(\d+)\s?%\s*$", zeile)
        if treffer and ssid:
            paare.append((ssid, int(treffer[1])))
    return _sortiert(paare)


# Nur Zahlen, damit die Anzeigesprache keine Rolle spielt. InterfaceType: 6 Ethernet, 71 WLAN (IANA).
_ROUTEN = ("$ErrorActionPreference='SilentlyContinue';"
           "Get-NetRoute -DestinationPrefix '0.0.0.0/0' | ForEach-Object {"
           "$a = Get-NetAdapter -InterfaceIndex $_.InterfaceIndex;"
           "'{0} {1} {2}' -f ([int]$_.RouteMetric + [int]$_.InterfaceMetric),"
           "[int]$a.InterfaceType,[int][bool]$a.HardwareInterface }; 'fertig'")


class _Windows(_Abbrechbar):
    sicht_verlaesslich = False

    def _netsh(self, *argumente, frist=15):
        self._pruefen()
        return _ausfuehren(["netsh", "wlan", *argumente], frist)

    def _schnittstellen(self):
        code, aus, _ = self._netsh("show", "interfaces")
        stellen = netsh_schnittstellen(aus) if code == 0 else []
        return sorted(stellen, key=lambda s: s[1] is None)

    def interface(self):
        stellen = self._schnittstellen()
        return stellen[0][0] if stellen else None

    def aktive_verbindung(self):
        stellen = self._schnittstellen()
        return stellen[0][2] if stellen else None

    def aktive_ssid(self):
        stellen = self._schnittstellen()
        return stellen[0][1] if stellen else None

    def gateway(self, geraet):
        return None

    def netze(self, neu=False):
        code, aus, _ = self._netsh("show", "networks", "mode=bssid")
        if code:
            raise WlanFehler("Windows gibt die WLAN-Liste nicht frei. Bitte WLAN und Standortdienste "
                             "einschalten oder von Hand verbinden. " + VON_HAND)
        return netsh_netze(aus)

    def _geraet(self):
        geraet = self.interface()
        if not geraet:
            raise WlanFehler("Kein WLAN-Gerät gefunden. " + VON_HAND)
        return geraet

    def _profil(self, ssid, passwort, geraet):
        name = PROFIL + ssid
        self._netsh("delete", "profile", f"name={name}")    # neu angelegt steht es oben in der Liste
        kennung, pfad = tempfile.mkstemp(suffix=".xml")
        try:
            with os.fdopen(kennung, "w", encoding="utf-8") as datei:
                datei.write(profil_xml(name, ssid, passwort))
            code, _, _ = self._netsh("add", "profile", f"filename={pfad}", f"interface={geraet}", "user=current")
        finally:
            os.unlink(pfad)
        if code:
            raise WlanFehler("Das WLAN-Profil für die Kamera konnte nicht angelegt werden. " + VON_HAND)

    def _anstossen(self, ssid, geraet):
        return self._netsh("connect", f"name={PROFIL + ssid}", f"ssid={ssid}", f"interface={geraet}")[0]

    def verbinden(self, ssid, passwort):
        geraet = self._geraet()
        self._profil(ssid, passwort, geraet)
        code = self._anstossen(ssid, geraet)
        ende = time.monotonic() + 20
        while code == 0 and time.monotonic() < ende:
            if any(s[0] == geraet and s[1] == ssid for s in self._schnittstellen()):
                return geraet
            time.sleep(0.5)
        raise WlanFehler("Die Verbindung zum Kamera-WLAN ist fehlgeschlagen. Passwort prüfen, Kamera "
                         "näher heranholen und erneut versuchen.")

    def lage(self, passt):
        code, aus, _ = self._netsh("show", "interfaces")
        if code:
            raise WlanFehler("Windows gibt den WLAN-Zustand nicht frei.")
        namen = [ssid for _, ssid, _ in netsh_schnittstellen(aus) if ssid]
        kamera = next(filter(passt, namen), None)
        return ("kamera", kamera) if kamera else ("fremd" if namen else "getrennt", None)

    def signalstaerke(self, geraet):
        code, aus, _ = self._netsh("show", "interfaces", frist=5)
        return netsh_signal(aus, geraet) if code == 0 else None

    def suchen(self):
        """netsh kennt keinen Befehl dafür; Windows sucht selbst."""

    def sichtbare(self):
        return self.netze()

    def beitreten(self, ssid, passwort):
        geraet = self._geraet()
        if self._anstossen(ssid, geraet):       # Profil fehlt
            self._profil(ssid, passwort, geraet)
            self._anstossen(ssid, geraet)

    def in_benutzung(self):
        code, aus, _ = self._netsh("show", "interfaces")
        return code != 0 or any(ssid and (ist_kamera_ssid(ssid) or profil.startswith(PROFIL))
                                for _, ssid, profil in netsh_schnittstellen(aus))

    def abbrechen(self):
        stellen = self._schnittstellen()
        if stellen and not any(ssid for _, ssid, _ in stellen):
            self._netsh("disconnect", f"interface={stellen[0][0]}")

    def aufraeumen(self):
        self._netsh("delete", "profile", f"name={PROFIL}*")     # Platzhalter sind laut Microsoft erlaubt

    def internet_ueber_kabel(self):
        self._pruefen()
        code, aus, _ = _ausfuehren(["powershell", "-NoProfile", "-NonInteractive", "-Command", _ROUTEN], 6)
        if code or "fertig" not in aus:
            return None
        arten = {"6": "ethernet", "71": "wifi"}
        zeilen = re.findall(r"^(\d+) (\d+) ([01])\s*$", aus, re.M)
        return _kabel([(int(metrik), arten.get(art) if echt == "1" else None) for metrik, art, echt in zeilen])

    def trennen(self, vorherige, warten=True):
        stellen = self._schnittstellen()
        geraet, ssid, profil = stellen[0] if stellen else (None, None, None)
        if ssid and profil == vorherige and profil.startswith(PROFIL):
            return
        fehler = False
        if ssid and (profil == vorherige or not (profil.startswith(PROFIL) or ist_kamera_ssid(ssid))):
            pass        # schon in einem anderen WLAN
        elif geraet and vorherige:
            fehler = self._netsh("connect", f"name={vorherige}", f"interface={geraet}")[0] != 0
        elif geraet:
            self._netsh("disconnect", f"interface={geraet}")
        self.aufraeumen()       # sonst würde Windows die Kamera später von selbst wieder verbinden
        if fehler:
            raise WlanFehler("Das vorherige WLAN konnte nicht wiederhergestellt werden. "
                             "Bitte in den WLAN-Einstellungen von Hand verbinden.")


class _VonHand(_Abbrechbar):
    sicht_verlaesslich = True

    def interface(self):
        return None

    aktive_verbindung = aktive_ssid = internet_ueber_kabel = suchen = abbrechen = aufraeumen = \
        in_benutzung = interface

    def lage(self, passt):
        raise WlanFehler(VON_HAND)

    def gateway(self, geraet):
        return None

    signalstaerke = gateway

    def netze(self, neu=False):
        raise WlanFehler(VON_HAND)

    def verbinden(self, ssid, passwort):
        raise WlanFehler(VON_HAND)

    def trennen(self, vorherige, warten=True):
        pass


def _system(stopp=None):
    if sys.platform.startswith("linux"):
        return _Linux(stopp)
    return _Windows(stopp) if sys.platform == "win32" else _VonHand(stopp)


# --- Schnittstelle ---------------------------------------------------------------------------

_SPERRE = threading.RLock()     # aufraeumen() darf kein gerade angelegtes Profil löschen
_vorherige = None               # WLAN vor verbinden(); Waechter stellt es beim Aufgeben wieder her


def interface():
    try:
        return _system().interface()
    except WlanFehler:
        return None


def aktive_verbindung():
    """Kennung der aktiven WLAN-Verbindung: UUID (Linux) oder Profilname (Windows)."""
    try:
        return _system().aktive_verbindung()
    except WlanFehler:
        return None


def aktive_ssid():
    return _system().aktive_ssid()


def gateway(geraet):
    return _system().gateway(geraet)


def netze():
    return _system().netze()


def verbinden(ssid=STANDARD_SSID, passwort=STANDARD_PASSWORT):
    """Verbindet mit der Kamera. STANDARD_SSID steht für das stärkste Netz, das so beginnt."""
    with _SPERRE:
        return _verbinden(ssid, passwort)


def _verbinden(ssid, passwort):
    global _vorherige
    system = _system()
    aktiv = system.aktive_ssid()
    if aktiv and _passt(aktiv, ssid):
        return system.interface()
    if passwort and not 8 <= len(passwort) <= 63:
        raise WlanFehler("Das WLAN-Passwort muss 8 bis 63 Zeichen lang sein.")
    ziel = None
    for versuch in range(3):
        ziel = next((name for name, _ in system.netze(neu=versuch > 0) if _passt(name, ssid)), None)
        if ziel:
            break
        time.sleep(2)
    if not ziel:
        raise WlanFehler(f"Das Kamera-WLAN „{ssid}“ ist nicht zu sehen. Ist die Kamera eingeschaltet und in der Nähe?")
    vorherige = system.aktive_verbindung()
    try:
        geraet = system.verbinden(ziel, passwort)
    except WlanFehler:
        try:
            system.trennen(vorherige)
        except WlanFehler:
            pass
        raise
    _vorherige = vorherige or _vorherige
    return geraet


def trennen(vorherige_uuid=None):
    """Trennt die Kamera und stellt das vorherige WLAN wieder her. Andere WLANs bleiben unberührt."""
    global _vorherige
    with _SPERRE:
        _vorherige = None
        _system().trennen(vorherige_uuid)


def aufraeumen():
    """Entfernt das eigene Profil nach einem Absturz, außer das Kamera-WLAN ist gerade in Benutzung."""
    with _SPERRE:
        try:
            system = _system()
            if not system.in_benutzung():
                system.aufraeumen()
        except WlanFehler:
            pass


def internet_ueber_kabel():
    """True, wenn die beste Standardroute über ein Netzwerkkabel führt; None, wenn das unklar ist.
    Wertet nur die Routen aus und fragt nichts im Internet ab."""
    try:
        return _system().internet_ueber_kabel()
    except (WlanFehler, ValueError, TypeError, AttributeError):
        return None


def signalstaerke(interface=None):
    """Signal des verbundenen WLANs in Prozent oder None. Löst nie eine Suche nach Netzen aus."""
    try:
        return _system().signalstaerke(interface)
    except WlanFehler:
        return None


class Waechter:
    """Holt das Kamera-WLAN zurück, wenn der Computer es verliert oder in ein anderes Netz wechselt.

    on_status(zustand, text) läuft im Wächter-Thread. Nach stop() kommt kein Aufruf und kein Eingriff mehr."""

    ABSTAND = 2.5
    PAUSEN = (8, 15, 25, 40)    # zwischen zwei Versuchen
    VERSUCH = 30                # so lange darf ein laufender Verbindungsaufbau dauern
    UNSICHTBAR = 60             # Kamera so lange nicht zu sehen: vermutlich ausgeschaltet
    GESAMT = 180                # so lange höchstens ohne Erfolg versuchen
    BEITRITTE, FENSTER = 3, 120  # so oft zurückgeholt: Der Benutzer will offenbar ein anderes Netz

    def __init__(self, ssid, passwort, on_status):
        self._wunsch, self._passwort, self._on_status = ssid or STANDARD_SSID, passwort, on_status
        self._uhr = time.monotonic
        self._stopp, self._thread, self._sperre = threading.Event(), None, threading.Lock()
        self._zuruecksetzen()

    def _zuruecksetzen(self):
        self._system = _system(self._stopp)
        self._ssid = None           # genauer Name, sobald bekannt
        self._gemeldet = self._versucht = False
        self._verloren = None
        self._beitritte = []

    def start(self):
        with self._sperre:
            if self._thread and self._thread.is_alive():
                if not self._stopp.is_set() or self._thread is threading.current_thread():
                    return
                self._thread.join()
            self._stopp = threading.Event()
            self._zuruecksetzen()
            self._thread = threading.Thread(target=self._lauf, args=(self._stopp,), daemon=True, name="Waechter")
            self._thread.start()

    def stop(self):
        """Wartet nur auf einen gerade laufenden Befehl, normalerweise deutlich unter einer Sekunde."""
        self._stopp.set()
        if self._thread is threading.current_thread():
            return                  # aus on_status heraus; auf sich selbst kann er nicht warten
        with self._sperre:
            self._stopp.set()
            if self._thread:
                self._thread.join()
            if self._versucht:      # angestoßene Verbindung nicht nachträglich zustande kommen lassen
                self._versucht = False
                try:
                    _system().abbrechen()
                except WlanFehler:
                    pass

    def _lauf(self, stopp):
        while not stopp.is_set():
            try:
                if not self._schritt():
                    return
            except Exception as fehler:     # der Wächter darf das Programm nie stören
                print(f"WLAN-Wächter: {fehler!r}")
            stopp.wait(self.ABSTAND)

    def _melden(self, zustand, text):
        if not self._stopp.is_set():
            self._on_status(zustand, text)

    def _passt(self, ssid):
        return ssid == self._ssid if self._ssid else _passt(ssid, self._wunsch)

    def _schritt(self):
        """Eine Prüfung; False, wenn der Wächter aufgibt."""
        jetzt = self._uhr()
        try:
            lage, ssid = self._system.lage(self._passt)
        except WlanFehler:
            return True             # Zustand unbekannt: nichts anfassen
        if lage == "kamera":
            self._ssid, self._versucht = ssid, False
            if self._verloren is not None:
                self._verloren = None
                self._beitritte.append(jetzt)
                self._gemeldet = True
                self._melden("wiederverbunden", "Kamera-WLAN wieder verbunden.")
            elif not self._gemeldet:
                self._gemeldet = True
                self._melden("ok", "Kamera-WLAN verbunden.")
            return True
        if self._verloren is None:
            self._verloren = self._gesehen = self._naechster = self._gesucht = jetzt
            self._nummer, self._versuch = 0, None
            self._beitritte = [b for b in self._beitritte if jetzt - b <= self.FENSTER]
            if len(self._beitritte) >= self.BEITRITTE:
                return self._aufgeben("Der Computer wechselt immer wieder in ein anderes WLAN. "
                                      "Das Kamera-WLAN wird nicht mehr zurückgeholt.")
            self._melden("verloren", "Kamera-WLAN verloren. Verbinde neu …")
        if lage == "verbindet" and self._versuch is not None and jetzt - self._versuch < self.VERSUCH:
            return True
        ziel = None
        try:
            if jetzt - self._gesucht >= 10:
                self._gesucht = jetzt
                self._system.suchen()
            ziel = next((name for name, _ in self._system.sichtbare() if self._passt(name)), None)
        except WlanFehler:
            pass
        if ziel:
            self._gesehen = jetzt
        if jetzt - self._gesehen >= self.UNSICHTBAR:
            return self._aufgeben("Die Kamera ist nicht mehr zu sehen. Ist sie ausgeschaltet?")
        if jetzt - self._verloren >= self.GESAMT:
            return self._aufgeben("Das Kamera-WLAN lässt sich nicht wieder verbinden.")
        if not ziel and not self._system.sicht_verlaesslich:
            ziel = self._ssid
        if ziel and jetzt >= self._naechster:
            self._versuch = jetzt
            self._naechster = jetzt + self.PAUSEN[min(self._nummer, len(self.PAUSEN) - 1)]
            self._nummer += 1
            self._versucht = True
            try:
                self._system.beitreten(ziel, self._passwort)
            except WlanFehler:
                pass
        return True

    def _aufgeben(self, text):
        # Ein inzwischen aktives anderes WLAN lässt trennen() in Ruhe.
        try:
            self._system.trennen(_vorherige, warten=False)
        except WlanFehler:
            pass
        self._versucht = False
        self._melden("aufgegeben", text)
        return False
