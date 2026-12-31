import os
import threading
import time
import unittest
from unittest import mock
from xml.etree import ElementTree

from endoskop import wlan

KAMERA = "KSTOOLS CAM-1234"


class NmcliAttrappe:
    def __init__(self, aktiv="u-heim", netze=None, up_fehler=""):
        self.aktiv, self.up_fehler, self.befehle = aktiv, up_fehler, []
        self.netze = netze if netze is not None else ["Haus\\:1\\\\2:80", "KSTOOLS CAM-0001:40", f"{KAMERA}:70", ":90",
                                                      f"{KAMERA}:50"]
        self.profile = {"u-heim": ("Heim: oben", "Heim: oben")}
        self.stand = "activated"

    def __call__(self, befehl, frist=15):
        assert befehl[0] == "nmcli"
        a = befehl[1:]
        self.befehle.append(a)
        schutz = lambda t: t.replace("\\", "\\\\").replace(":", "\\:")
        if a[-1] == "device":
            zustand = "connected" if self.aktiv else "disconnected"
            return 0, f"enp4s0:ethernet:connected\nwlan1:wifi:unavailable\nwlan0:wifi:{zustand}\np2p:wifi-p2p:disconnected\n", ""
        if "wifi" in a and "list" in a:
            return 0, "\n".join(self.netze) + "\n", ""
        if a[-1] == "--active" and a[2] != "UUID,TYPE,DEVICE,NAME":
            if not self.aktiv:
                return 0, "", ""
            werte = {"UUID": self.aktiv, "TYPE": "802-11-wireless", "STATE": self.stand,
                     "NAME": schutz(self.profile[self.aktiv][0])}
            return 0, ":".join(werte[s] for s in a[2].split(",")) + "\n", ""
        if a[-1] == "--active":
            zeilen = ["u-lan:802-3-ethernet:enp4s0:Kabel"]
            if self.aktiv:
                zeilen.append(f"{self.aktiv}:802-11-wireless:wlan0:{schutz(self.profile[self.aktiv][0])}")
            return 0, "\n".join(zeilen) + "\n", ""
        if a[0] == "-g":
            return 0, schutz(self.profile[a[-1]][1]) + "\n", ""
        if a == ["-t", "-f", "UUID,TYPE,NAME", "connection", "show"]:
            return 0, "".join(f"{u}:802-11-wireless:{schutz(n)}\n" for u, (n, _) in self.profile.items()), ""
        if "add" in a:
            self.profile["u-neu"] = (a[a.index("con-name") + 1], a[a.index("ssid") + 1])
        if "delete" in a:
            del self.profile[a[-1]]
        if "up" in a:
            uuid = a[a.index("uuid") + 1]
            if self.up_fehler and uuid == "u-neu":
                self.aktiv = None
                return 4, "", self.up_fehler
            self.aktiv = uuid
        if "down" in a:
            self.aktiv = None
        return 0, "", ""

    def mit(self, wort):
        return [a for a in self.befehle if wort in a]


class Linux(unittest.TestCase):
    def einrichten(self, **argumente):
        attrappe = NmcliAttrappe(**argumente)
        for flicken in (mock.patch.object(wlan, "_ausfuehren", attrappe), mock.patch.object(wlan.sys, "platform", "linux"),
                        mock.patch.object(wlan.time, "sleep")):
            flicken.start()
            self.addCleanup(flicken.stop)
        return attrappe

    def test_felder(self):
        self.assertEqual(wlan._felder(r"a\:b:c\\:"), ["a:b", "c\\", ""])

    def test_abfragen(self):
        self.einrichten()
        self.assertEqual(wlan.interface(), "wlan0")
        self.assertEqual(wlan.aktive_verbindung(), "u-heim")
        self.assertEqual(wlan.aktive_ssid(), "Heim: oben")
        self.assertEqual(wlan.netze(), [("Haus:1\\2", 80), (KAMERA, 70), ("KSTOOLS CAM-0001", 40)])

    def test_verbinden_und_trennen(self):
        attrappe = self.einrichten()
        self.assertEqual(wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT), "wlan0")
        neu = attrappe.mit("add")[0]
        self.assertEqual(neu[neu.index("ssid") + 1], KAMERA)
        for name, wert in (("connection.autoconnect", "no"), ("ipv4.never-default", "yes"),
                           ("ipv6.never-default", "yes"), ("802-11-wireless-security.psk", "12345678")):
            self.assertEqual(neu[neu.index(name) + 1], wert)
        wlan.trennen("u-heim")
        self.assertEqual(attrappe.aktiv, "u-heim")
        wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)
        self.assertEqual(len(attrappe.mit("add")), 1)
        self.assertEqual(len(attrappe.mit("modify")), 1)

    def test_schon_verbunden(self):
        attrappe = self.einrichten(aktiv="u-kam")
        attrappe.profile["u-kam"] = (KAMERA, KAMERA)
        self.assertEqual(wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT), "wlan0")
        wlan.trennen("u-kam")
        self.assertFalse(attrappe.mit("up") + attrappe.mit("add") + attrappe.mit("down"))

    def test_falsches_passwort_stellt_altes_wlan_wieder_her(self):
        attrappe = self.einrichten(up_fehler="Error: Secrets were required, but not provided.")
        with self.assertRaisesRegex(wlan.WlanFehler, "Passwort"):
            wlan.verbinden(wlan.STANDARD_SSID, "falsch123")
        self.assertEqual(attrappe.aktiv, "u-heim")

    def test_nicht_sichtbar(self):
        attrappe = self.einrichten(netze=["Heim:80"])
        with self.assertRaisesRegex(wlan.WlanFehler, "nicht zu sehen"):
            wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)
        self.assertFalse(attrappe.mit("up"))

    def test_trennen_laesst_fremdes_wlan_in_ruhe(self):
        attrappe = self.einrichten()
        wlan.trennen("u-anderes")
        self.assertEqual(attrappe.aktiv, "u-heim")
        self.assertFalse(attrappe.mit("down"))

    def test_gateway_aus_dhcp(self):
        self.einrichten()
        text = "IP4.GATEWAY:\nDHCP4.OPTION[3]:dhcp_server_identifier = 10.0.0.2\nDHCP4.OPTION[24]:routers = 10.0.0.1\n"
        with mock.patch.object(wlan, "_ausfuehren", return_value=(0, text, "")):
            self.assertEqual(wlan.gateway("wlan0"), "10.0.0.1")


GUID = "01234567-89ab-cdef-0123-456789abcdef"
VERBUNDEN = """
Es ist 1 Schnittstelle auf dem System vorhanden:

    Name                   : WLAN
    Beschreibung           : Intel(R) Wi-Fi 6
    GUID                   : {guid}
    Physische Adresse      : 00:11:22:33:44:55
    Status                 : Verbunden
    SSID                   : {ssid}
    BSSID                  : 00:11:22:33:44:66
    Kanal                  : 6
    Signal                 : 99%
{rssi}    Profil                 : {profil}

    Status des gehosteten Netzwerks  : Nicht verfügbar
"""
GETRENNT = f"""
There are 1 interfaces on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 6
    GUID                   : {GUID}
    Physical address       : 00:11:22:33:44:55
    State                  : disconnected
    Radio status           : Hardware On
                             Software On
"""
NETZE = f"""
Schnittstellenname : WLAN
Momentan sind 3 Netzwerke sichtbar.

SSID 1 : Heim: oben
    Netzwerktyp             : Infrastruktur
    BSSID 1                 : 00:11:22:33:44:66
         Signal             : 80%
         Kanalauslastung    : 12 (5 %)

SSID 2 : {KAMERA}
    BSSID 1                 : 00:11:22:33:44:77
         Signal             : 40%
    BSSID 2                 : 00:11:22:33:44:88
         Signal             : 60%

SSID 3 :
    BSSID 1                 : 00:11:22:33:44:99
         Signal             : 99%
"""


class NetshAttrappe:
    def __init__(self, ssid="Heim", profil="Heim-Profil"):
        self.ssid, self.profil, self.befehle, self.xml, self.pfad = ssid, profil, [], None, None

    def __call__(self, befehl, frist=15):
        a = befehl[2:]
        self.befehle.append(a)
        if a == ["show", "interfaces"]:
            return 0, VERBUNDEN.format(guid=GUID, ssid=self.ssid, profil=self.profil,
                                       rssi="    Rssi : -45\n") if self.ssid else GETRENNT, ""
        if a[1] == "networks":
            return 0, NETZE, ""
        werte = dict(x.split("=", 1) for x in a if "=" in x)
        if a[0] == "add":
            self.pfad = werte["filename"]
            with open(self.pfad, encoding="utf-8") as datei:
                self.xml = datei.read()
        if a[0] == "connect":
            self.profil, self.ssid = werte["name"], werte.get("ssid", "Heim")
        if a[0] == "disconnect":
            self.ssid = None
        return 0, "", ""


class Windows(unittest.TestCase):
    def setUp(self):
        self.netsh = NetshAttrappe()
        for flicken in (mock.patch.object(wlan, "_ausfuehren", self.netsh), mock.patch.object(wlan.sys, "platform", "win32"),
                        mock.patch.object(wlan.time, "sleep")):
            flicken.start()
            self.addCleanup(flicken.stop)

    def test_abfragen(self):
        self.assertEqual((wlan.interface(), wlan.aktive_verbindung(), wlan.aktive_ssid()), ("WLAN", "Heim-Profil", "Heim"))
        self.assertEqual(wlan.netze(), [("Heim: oben", 80), (KAMERA, 60)])
        self.netsh.ssid = None
        self.assertEqual((wlan.interface(), wlan.aktive_verbindung()), ("Wi-Fi", None))

    def test_verbinden_und_trennen(self):
        self.assertEqual(wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT), "WLAN")
        self.assertEqual(self.netsh.ssid, KAMERA)
        self.assertFalse(os.path.exists(self.netsh.pfad))
        wlan.trennen("Heim-Profil")
        self.assertEqual(self.netsh.profil, "Heim-Profil")

    def test_xml_maskiert(self):
        baum = ElementTree.fromstring(wlan.profil_xml("P<", "A&B <x>", "12&<>'\"78").encode())
        texte = [e.text for e in baum.iter()]
        self.assertIn("A&B <x>", texte)
        self.assertIn("12&<>'\"78", texte)

    def test_keine_freigabe(self):
        with mock.patch.object(wlan, "_ausfuehren", return_value=(1, "", "")):
            self.assertIsNone(wlan.interface())
            with self.assertRaisesRegex(wlan.WlanFehler, "Standortdienste"):
                wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)


class Aufraeumen(unittest.TestCase):
    einrichten = Linux.einrichten

    def test_linux(self):
        attrappe = self.einrichten()
        attrappe.profile["u-alt"] = (wlan.PROFIL + KAMERA, KAMERA)
        wlan.aufraeumen()
        self.assertEqual(list(attrappe.profile), ["u-heim"])

    def test_linux_in_benutzung(self):
        for name, ssid in ((wlan.PROFIL + "Anders", "Anders"), (KAMERA, KAMERA)):
            attrappe = self.einrichten(aktiv="u-alt")
            attrappe.profile["u-alt"] = (name, ssid)
            wlan.aufraeumen()
            self.assertIn("u-alt", attrappe.profile)

    def test_windows(self):
        for ssid, profil, erwartet in (("Heim", "Heim", 1), (None, None, 1), (KAMERA, wlan.PROFIL + KAMERA, 0),
                                       (KAMERA, KAMERA, 0)):
            netsh = NetshAttrappe(ssid, profil)
            with mock.patch.object(wlan, "_ausfuehren", netsh), mock.patch.object(wlan.sys, "platform", "win32"):
                wlan.aufraeumen()
            geloescht = [a for a in netsh.befehle if a[0] == "delete"]
            self.assertEqual(geloescht, [["delete", "profile", f"name={wlan.PROFIL}*"]] * erwartet)


class Kabel(unittest.TestCase):
    def linux(self, routen, code=0):
        geraete = "enp4s0:ethernet\nwlan0:wifi\ntun0:tun\n"
        with mock.patch.object(wlan.sys, "platform", "linux"), mock.patch.object(
                wlan, "_ausfuehren", lambda b, f=0: (code, routen, "") if b[0] == "ip" else (0, geraete, "")):
            return wlan.internet_ueber_kabel()

    def test_linux(self):
        kabel, funk = '{"dev":"enp4s0","metric":100,"flags":[]}', '{"dev":"wlan0","metric":600,"flags":[]}'
        self.assertIs(self.linux(f"[{funk},{kabel}]"), True)
        self.assertIs(self.linux(f"[{funk}]"), False)
        self.assertIs(self.linux(f"[{funk},{kabel.replace('100', '20100')}]"), False)
        self.assertIs(self.linux(f"[{funk},{kabel.replace('[]', chr(91) + chr(34) + 'linkdown' + chr(34) + chr(93))}]"),
                      False)
        self.assertIs(self.linux('[{"dev":"tun0"},' + kabel + "]"), True)
        self.assertIs(self.linux("[]"), False)
        self.assertIsNone(self.linux('[{"dev":"tun0"}]'))
        self.assertIsNone(self.linux("kein json"))
        self.assertIsNone(self.linux("", code=1))

    def test_windows(self):
        faelle = (("25 6 1\r\n50 71 1\r\nfertig\r\n", True), ("35 71 1\r\n5 6 0\r\nfertig\r\n", False),
                  ("fertig\r\n", False), ("5 6 0\r\nfertig\r\n", None), ("", None))
        for text, erwartet in faelle:
            with self.subTest(text), mock.patch.object(wlan.sys, "platform", "win32"), \
                    mock.patch.object(wlan, "_ausfuehren", return_value=(0, text, "")):
                self.assertIs(wlan.internet_ueber_kabel(), erwartet)


class Signal(unittest.TestCase):
    PROC = """Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
"""

    def linux(self, zeilen, nmcli="", geraet=None):
        befehle = []

        def ausfuehren(befehl, frist=15):
            befehle.append(befehl)
            return 0, "wlan1:wifi:connected\n" if befehl[-1] == "device" else nmcli, ""
        with mock.patch.object(wlan.sys, "platform", "linux"), mock.patch.object(wlan, "_ausfuehren", ausfuehren), \
                mock.patch.object(wlan, "_proc_wireless", return_value=self.PROC + zeilen):
            return wlan.signalstaerke(geraet), befehle

    def test_proc(self):
        for pegel, erwartet in (("-50.", 100), ("-70.", 50), ("-90.", 0), ("-30.", 100), ("-100", 0)):
            zeile = f" wlan0: 0000   60.  {pegel}  -256        0      0\n"
            self.assertEqual(self.linux(zeile), (erwartet, []))
            self.assertEqual(self.linux(zeile, geraet="wlan0"), (erwartet, []))

    def test_mehrere_geraete(self):
        zeilen = "wlan0: 0000 60. -50. -256 0\nwlan1: 0000 60. -70. -256 0\n"
        self.assertEqual(self.linux(zeilen)[0], 50)
        self.assertEqual(self.linux(zeilen, geraet="wlan0")[0], 100)

    def test_ersatz_ohne_suche(self):
        for zeilen in ("", "wlan0: 0000 0 0 0 0\n", "wlan0: 0000 0 -256 -256 0\n", "wlan0: 0000 60 206 0 0\n"):
            wert, befehle = self.linux(zeilen, "no:90\nyes:64\n", "wlan0")
            self.assertEqual(wert, 64)
            self.assertEqual([b[-2:] for b in befehle], [["--rescan", "no"]])
        self.assertIsNone(self.linux("", "no:90\n")[0])

    def test_windows(self):
        text = VERBUNDEN.format(guid=GUID, ssid=KAMERA, profil="100%", rssi="    Rssi : -45\n")
        faelle = ((0, text, None, 99), (0, text, "WLAN", 99), (0, text, "WLAN 2", None), (0, GETRENNT, None, None),
                  (1, "", None, None))
        for code, aus, geraet, erwartet in faelle:
            with mock.patch.object(wlan.sys, "platform", "win32"), \
                    mock.patch.object(wlan, "_ausfuehren", return_value=(code, aus, "")):
                self.assertEqual(wlan.signalstaerke(geraet), erwartet)

    def test_ohne_unterstuetzung(self):
        with mock.patch.object(wlan.sys, "platform", "darwin"):
            self.assertIsNone(wlan.signalstaerke())
        with mock.patch.object(wlan.sys, "platform", "linux"), mock.patch.object(wlan, "_proc_wireless", return_value=""), \
                mock.patch.object(wlan.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(wlan.signalstaerke())


class WaechterFall(unittest.TestCase):
    """Ruft _schritt() mit gestellter Uhr auf, ohne Thread."""
    einrichten = Linux.einrichten

    def waechter(self, ssid=wlan.STANDARD_SSID):
        self.zeit, self.status = 1000.0, []
        w = wlan.Waechter(ssid, "12345678", lambda z, t: self.status.append(z))
        w._uhr = lambda: self.zeit
        return w

    def laufen(self, w, sekunden):
        ende = self.zeit + sekunden
        while self.zeit < ende:
            self.zeit += w.ABSTAND
            if not w._schritt():
                return False
        return True


class WaechterLinux(WaechterFall):
    def verbunden(self):
        attrappe = self.einrichten()
        flicken = mock.patch.object(wlan, "_vorherige", None)
        flicken.start()
        self.addCleanup(flicken.stop)
        wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)
        attrappe.befehle.clear()
        return attrappe, self.waechter()

    def test_ruhig_solange_verbunden(self):
        attrappe, w = self.verbunden()
        self.assertTrue(self.laufen(w, 60))
        self.assertEqual(self.status, ["ok"])
        self.assertTrue(all(a[-1] == "--active" for a in attrappe.befehle))
        self.assertLessEqual(len(attrappe.befehle), 60 / w.ABSTAND + 1)

    def test_verlust_und_wechsel_in_heimnetz(self):
        for neu in (None, "u-heim"):
            attrappe, w = self.verbunden()
            self.laufen(w, 5)
            attrappe.aktiv = neu
            self.laufen(w, 10)
            self.assertEqual(attrappe.aktiv, "u-neu")
            self.assertEqual(self.status, ["ok", "verloren", "wiederverbunden"])
            self.assertFalse([a for a in attrappe.befehle if "u-heim" in a and ("modify" in a or "delete" in a)])

    def test_kamera_aus_stellt_vorheriges_wlan_her(self):
        attrappe, w = self.verbunden()
        self.laufen(w, 5)
        attrappe.aktiv, attrappe.netze = None, ["Heim:80"]
        beginn = self.zeit
        self.assertFalse(self.laufen(w, 200))
        self.assertAlmostEqual(self.zeit - beginn, w.UNSICHTBAR, delta=6)
        self.assertEqual(attrappe.aktiv, "u-heim")
        self.assertEqual(self.status, ["ok", "verloren", "aufgegeben"])
        self.assertEqual(len(attrappe.mit("up")), 1)

    def test_versuche_scheitern_mit_wachsenden_pausen(self):
        attrappe, w = self.verbunden()
        self.laufen(w, 5)
        attrappe.aktiv, attrappe.up_fehler = None, "weg"
        zeiten, beitreten = [], w._system.beitreten
        w._system.beitreten = lambda *a: (zeiten.append(self.zeit), beitreten(*a))
        self.assertFalse(self.laufen(w, 400))
        pausen = [b - a for a, b in zip(zeiten, zeiten[1:])]
        self.assertEqual(pausen, sorted(pausen))
        self.assertLessEqual(len(zeiten), 8)
        self.assertEqual(self.status[-1], "aufgegeben")
        self.assertEqual(attrappe.aktiv, "u-heim")

    def test_laufender_aufbau_wird_nicht_gestoert(self):
        attrappe, w = self.verbunden()
        self.laufen(w, 5)
        attrappe.aktiv, attrappe.stand = None, "activating"
        self.laufen(w, 25)
        self.assertEqual(len(attrappe.mit("up")), 1)
        self.assertEqual(self.status, ["ok", "verloren"])
        attrappe.stand = "activated"
        self.laufen(w, 3)
        self.assertEqual(self.status[-1], "wiederverbunden")

    def test_benutzer_setzt_sich_durch(self):
        attrappe, w = self.verbunden()
        self.laufen(w, 5)
        for _ in range(3):
            attrappe.aktiv = "u-heim"
            self.assertTrue(self.laufen(w, 10))
            self.assertEqual(attrappe.aktiv, "u-neu")
        attrappe.aktiv = "u-heim"
        self.assertFalse(self.laufen(w, 10))
        self.assertEqual(attrappe.aktiv, "u-heim")
        self.assertEqual(self.status[-1], "aufgegeben")

    def test_seltene_verluste_fuehren_nicht_zum_aufgeben(self):
        attrappe, w = self.verbunden()
        for _ in range(6):
            self.laufen(w, 90)
            attrappe.aktiv = None
        self.assertTrue(self.laufen(w, 10))

    def test_unbekannter_zustand_aendert_nichts(self):
        attrappe, w = self.verbunden()
        self.laufen(w, 5)
        with mock.patch.object(wlan, "_ausfuehren", return_value=(8, "", "")):
            self.assertTrue(self.laufen(w, 300))
        self.assertEqual(self.status, ["ok"])


class WaechterStop(WaechterFall):
    """Mit echtem Thread."""
    verbunden = WaechterLinux.verbunden

    def test_stop_waehrend_beitritt(self):
        attrappe, w = self.verbunden()
        attrappe.aktiv, attrappe.stand = None, "activating"
        im_befehl, weiter = threading.Event(), threading.Event()

        def langsam(befehl, frist=15):
            if "modify" in befehl:
                im_befehl.set()
                weiter.wait(5)
            return attrappe(befehl, frist)
        with mock.patch.object(wlan, "_ausfuehren", langsam):
            w.start()
            self.assertTrue(im_befehl.wait(5))
            threading.Timer(0.1, weiter.set).start()
            w.stop()
            self.assertFalse(attrappe.mit("up"))        # der nächste Befehl beginnt nicht mehr
            anzahl, meldungen = len(attrappe.befehle), len(self.status)
            w.stop()
            time.sleep(0.05)
            self.assertEqual((len(attrappe.befehle), len(self.status)), (anzahl, meldungen))

    def test_stop_bricht_angestossenen_aufbau_ab(self):
        attrappe, w = self.verbunden()
        attrappe.aktiv, attrappe.stand = None, "activating"
        w.ABSTAND = 0.01
        w.start()
        ende = time.monotonic() + 5
        while not attrappe.mit("up") and time.monotonic() < ende:
            threading.Event().wait(0.01)
        w.stop()
        self.assertEqual(len(attrappe.mit("down")), 1)
        self.assertIsNone(attrappe.aktiv)

    def test_stop_gleichzeitig_aus_rueckruf_und_oberflaeche(self):
        _, w = self.verbunden()
        im_rueckruf = threading.Event()

        def rueckruf(zustand, text):
            im_rueckruf.set()
            time.sleep(0.1)
            w.stop()
        w._on_status = rueckruf
        w.start()
        self.assertTrue(im_rueckruf.wait(5))
        faden = threading.Thread(target=w.stop, daemon=True)
        faden.start()
        faden.join(5)
        self.assertFalse(faden.is_alive())

    def test_stop_aus_rueckruf_und_neustart(self):
        attrappe, w = self.verbunden()
        fertig = threading.Event()
        w._on_status = lambda z, t: (w.stop(), fertig.set())
        w.start()
        self.assertTrue(fertig.wait(5))
        w._thread.join(5)
        self.assertFalse(w._thread.is_alive())
        w._on_status = lambda z, t: self.status.append(z)
        w.start()
        ende = time.monotonic() + 5
        while not self.status and time.monotonic() < ende:
            threading.Event().wait(0.01)
        w.stop()
        self.assertEqual(self.status, ["ok"])


class WaechterWindows(WaechterFall):
    def setUp(self):
        Windows.setUp(self)
        flicken = mock.patch.object(wlan, "_vorherige", None)
        flicken.start()
        self.addCleanup(flicken.stop)
        wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)

    def test_profil(self):
        self.assertIn("<connectionMode>auto</connectionMode>\n<autoSwitch>false</autoSwitch>", self.netsh.xml)
        self.assertFalse([a for a in self.netsh.befehle if "profileorder" in a])

    def test_keine_suche_solange_verbunden(self):
        w = self.waechter()
        self.netsh.befehle.clear()
        self.laufen(w, 60)
        self.assertTrue(all(a == ["show", "interfaces"] for a in self.netsh.befehle))

    def test_zurueckholen(self):
        w = self.waechter()
        self.laufen(w, 5)
        self.netsh.ssid, self.netsh.profil = "Heim", "Heim-Profil"
        self.laufen(w, 10)
        self.assertEqual(self.netsh.ssid, KAMERA)
        self.assertEqual(self.status, ["ok", "verloren", "wiederverbunden"])

    def test_versucht_auch_bei_veralteter_liste_und_gibt_dann_auf(self):
        w = self.waechter()
        self.laufen(w, 5)
        self.netsh.ssid = None
        self.netsh.befehle.clear()
        with mock.patch.object(wlan._Windows, "sichtbare", return_value=[]), \
                mock.patch.object(wlan._Windows, "_anstossen", return_value=0) as anstossen:
            self.assertFalse(self.laufen(w, 100))
        self.assertGreaterEqual(anstossen.call_count, 2)
        self.assertEqual((self.netsh.ssid, self.netsh.profil), ("Heim", "Heim-Profil"))
        self.assertIn(["delete", "profile", f"name={wlan.PROFIL}*"], self.netsh.befehle)
        self.assertEqual(self.status[-1], "aufgegeben")

    def test_trennen_wechselt_direkt_und_entfernt_profil(self):
        self.netsh.befehle.clear()
        wlan.trennen("Heim-Profil")
        self.assertEqual([a[0] for a in self.netsh.befehle], ["show", "connect", "delete"])


class Andere(unittest.TestCase):
    def test_macos(self):
        with mock.patch.object(wlan.sys, "platform", "darwin"):
            self.assertIsNone(wlan.interface())
            self.assertIsNone(wlan.aktive_verbindung())
            wlan.trennen()
            wlan.aufraeumen()
            self.assertIsNone(wlan.internet_ueber_kabel())
            w = wlan.Waechter(None, "", self.fail)
            self.assertTrue(w._schritt())
            with self.assertRaisesRegex(wlan.WlanFehler, "KSTOOLS CAM"):
                wlan.verbinden(wlan.STANDARD_SSID, wlan.STANDARD_PASSWORT)

    def test_programm_fehlt(self):
        with mock.patch.object(wlan.subprocess, "run", side_effect=FileNotFoundError), \
                mock.patch.object(wlan.sys, "platform", "linux"):
            self.assertIsNone(wlan.interface())
            with self.assertRaisesRegex(wlan.WlanFehler, "nmcli"):
                wlan.netze()


if __name__ == "__main__":
    unittest.main()
