"""WLAN-Steuerung: Linux über nmcli, Windows über netsh, macOS nur von Hand."""
import os
import re
import subprocess
import sys
import tempfile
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


class _Linux:
    def _nmcli(self, *argumente, frist=15):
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

    def verbinden(self, ssid, passwort):
        geraet, name = self._geraet(), PROFIL + ssid
        einstellungen = [
            "connection.interface-name", geraet, "connection.autoconnect", "no",
            "802-11-wireless.ssid", ssid, "802-11-wireless.powersave", "2",
            "ipv4.method", "auto", "ipv4.never-default", "yes", "ipv4.ignore-auto-dns", "yes",
            "ipv4.ignore-auto-routes", "yes", "ipv4.dhcp-timeout", "20",
            "ipv6.method", "disabled", "ipv6.never-default", "yes"]
        if passwort:
            einstellungen += ["802-11-wireless-security.key-mgmt", "wpa-psk",
                              "802-11-wireless-security.psk", passwort]
        vorhanden = [uuid for uuid, art, n in self._tabelle("UUID,TYPE,NAME", "connection", "show")
                     if art == "802-11-wireless" and n == name]
        if vorhanden and passwort:
            code, _, _ = self._nmcli("connection", "modify", "uuid", vorhanden[0], *einstellungen)
        else:
            for uuid in vorhanden:
                self._nmcli("connection", "delete", "uuid", uuid)
            code, _, _ = self._nmcli("connection", "add", "type", "wifi", "con-name", name, "ifname", geraet,
                                     "ssid", ssid, *einstellungen)
            vorhanden = [uuid for uuid, art, n in self._tabelle("UUID,TYPE,NAME", "connection", "show")
                         if art == "802-11-wireless" and n == name]
        if code or not vorhanden:
            raise WlanFehler("Das WLAN-Profil für die Kamera konnte nicht angelegt werden. " + VON_HAND)
        code, _, fehler = self._nmcli("-w", "30", "connection", "up", "uuid", vorhanden[0], "ifname", geraet, frist=40)
        if code:
            if "ecrets" in fehler or "802-1x" in fehler:
                raise WlanFehler("Das WLAN-Passwort der Kamera stimmt nicht.")
            raise WlanFehler("Die Verbindung zum Kamera-WLAN ist fehlgeschlagen. "
                             "Kamera näher heranholen, aus- und einschalten und erneut versuchen.")
        return geraet

    def trennen(self, vorherige):
        aktiv = self._aktiv()
        if aktiv:
            uuid, name, _ = aktiv
            if uuid == vorherige or not (name.startswith(PROFIL) or ist_kamera_ssid(self._ssid(uuid) or "")):
                return
            self._nmcli("-w", "10", "connection", "down", "uuid", uuid)
        if vorherige:
            code, _, _ = self._nmcli("-w", "30", "connection", "up", "uuid", vorherige, frist=40)
            if code:
                raise WlanFehler("Das vorherige WLAN konnte nicht wiederhergestellt werden. "
                                 "Bitte in den WLAN-Einstellungen von Hand verbinden.")


# --- Windows ------------------------------------------------------------------------------

_PROFIL_XML = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
<name>{name}</name>
<SSIDConfig><SSID><name>{ssid}</name></SSID></SSIDConfig>
<connectionType>ESS</connectionType>
<connectionMode>manual</connectionMode>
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


def netsh_schnittstellen(text):
    """[(name, ssid oder None, profil oder None)]; stützt sich nur auf Werte, nicht auf übersetzte Namen."""
    paare = [(t[1], t[2].strip()) for t in (re.match(r"\s+(.+?)\s*:\s(.*)$", z) for z in text.splitlines()) if t]
    stellen = [i for i, (_, wert) in enumerate(paare) if _GUID.match(wert) and i >= 2]
    ergebnis = []
    for nr, stelle in enumerate(stellen):
        ende = stellen[nr + 1] - 2 if nr + 1 < len(stellen) else len(paare)
        block = paare[stelle:ende]
        ssid = next((wert for schluessel, wert in block if schluessel == "SSID"), None)
        profil = None
        signal = next((i for i, (_, wert) in enumerate(block) if re.fullmatch(r"\d+\s?%", wert)), None)
        if ssid and signal is not None:     # nach dem Signal folgt evtl. "Rssi : -45", dann das Profil
            profil = next((wert for _, wert in block[signal + 1:] if wert and not re.fullmatch(r"-\d+", wert)), None)
        ergebnis.append((paare[stelle - 2][1], ssid, (profil or ssid) if ssid else None))
    return ergebnis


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


class _Windows:
    def _netsh(self, *argumente, frist=15):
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

    def verbinden(self, ssid, passwort):
        geraet, name = self.interface(), PROFIL + ssid
        if not geraet:
            raise WlanFehler("Kein WLAN-Gerät gefunden. " + VON_HAND)
        kennung, pfad = tempfile.mkstemp(suffix=".xml")
        try:
            with os.fdopen(kennung, "w", encoding="utf-8") as datei:
                datei.write(profil_xml(name, ssid, passwort))
            code, _, _ = self._netsh("add", "profile", f"filename={pfad}", f"interface={geraet}", "user=current")
        finally:
            os.unlink(pfad)
        if code:
            raise WlanFehler("Das WLAN-Profil für die Kamera konnte nicht angelegt werden. " + VON_HAND)
        code, _, _ = self._netsh("connect", f"name={name}", f"ssid={ssid}", f"interface={geraet}")
        ende = time.monotonic() + 20
        while code == 0 and time.monotonic() < ende:
            if any(s[0] == geraet and s[1] == ssid for s in self._schnittstellen()):
                return geraet
            time.sleep(0.5)
        raise WlanFehler("Die Verbindung zum Kamera-WLAN ist fehlgeschlagen. Passwort prüfen, Kamera "
                         "näher heranholen und erneut versuchen.")

    def trennen(self, vorherige):
        stellen = self._schnittstellen()
        if not stellen:
            return
        geraet, ssid, profil = stellen[0]
        if ssid:
            if profil == vorherige or not (profil.startswith(PROFIL) or ist_kamera_ssid(ssid)):
                return
            self._netsh("disconnect", f"interface={geraet}")
        if vorherige:
            code, _, _ = self._netsh("connect", f"name={vorherige}", f"interface={geraet}")
            if code:
                raise WlanFehler("Das vorherige WLAN konnte nicht wiederhergestellt werden. "
                                 "Bitte in den WLAN-Einstellungen von Hand verbinden.")


class _VonHand:
    def interface(self):
        return None

    aktive_verbindung = aktive_ssid = interface

    def gateway(self, geraet):
        return None

    def netze(self, neu=False):
        raise WlanFehler(VON_HAND)

    def verbinden(self, ssid, passwort):
        raise WlanFehler(VON_HAND)

    def trennen(self, vorherige):
        pass


def _system():
    if sys.platform.startswith("linux"):
        return _Linux()
    return _Windows() if sys.platform == "win32" else _VonHand()


# --- Schnittstelle ---------------------------------------------------------------------------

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
        return system.verbinden(ziel, passwort)
    except WlanFehler:
        if vorherige:
            try:
                system.trennen(vorherige)
            except WlanFehler:
                pass
        raise


def trennen(vorherige_uuid=None):
    """Trennt die Kamera und stellt das vorherige WLAN wieder her. Andere WLANs bleiben unberührt."""
    _system().trennen(vorherige_uuid)
