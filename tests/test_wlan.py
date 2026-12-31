import os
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


class Andere(unittest.TestCase):
    def test_macos(self):
        with mock.patch.object(wlan.sys, "platform", "darwin"):
            self.assertIsNone(wlan.interface())
            self.assertIsNone(wlan.aktive_verbindung())
            wlan.trennen()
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
