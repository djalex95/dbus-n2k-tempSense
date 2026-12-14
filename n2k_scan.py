#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Busdiagnose fuer dbus-n2k-tempSense.

Hoert eine Weile mit und zeigt, was auf dem Bus wirklich los ist:

  * welche Knoten es gibt, mit NAME, Unique Number, Hersteller, Funktion,
    Geraeteklasse und Device Instance
  * welche PGNs jede Adresse sendet und wie oft
  * jede Temperaturmessung mit Instanz, Quelle und Wert
  * welche D-Bus-Dienste der Treiber daraus machen WUERDE - und warum er
    eine Messung gegebenenfalls verwirft

Damit laesst sich die Frage "warum taucht Sensor X nicht auf" ohne Raten
beantworten: entweder er sendet nichts, oder er sendet etwas anderes als
gedacht, oder der Treiber wirft es aus einem benannten Grund weg.

    python3 n2k_scan.py --channel can8

Rein passiv - kein Address Claim, kein einziges gesendetes Frame. Laeuft
gefahrlos neben dem Treiber. Address Claims kommen von selbst vorbei,
weil der Treiber sie alle 30 s global abfragt; deshalb ist die Vorgabe
35 Sekunden.
"""

import argparse
import errno
import socket
import struct
import sys
import time
from collections import Counter, OrderedDict

import n2k_can as n2k

PGN_NAMES = {
    59392: "ISO Acknowledgement",
    59904: "ISO Request",
    60928: "ISO Address Claim",
    65240: "Commanded Address",
    126208: "Group Function",
    126464: "PGN List",
    126993: "Heartbeat",
    126996: "Product Information",
    126998: "Configuration Information",
    127245: "Rudder",
    127250: "Vessel Heading",
    127257: "Attitude",
    127488: "Engine Parameters, Rapid",
    127489: "Engine Parameters, Dynamic",
    127500: "Load Controller Connection State",
    127501: "Binary Status Report",
    127505: "Fluid Level",
    127506: "DC Detailed Status",
    127508: "Battery Status",
    128267: "Water Depth",
    129025: "Position, Rapid",
    129026: "COG & SOG, Rapid",
    129029: "GNSS Position Data",
    130310: "Environmental Parameters (obsolet)",
    130311: "Environmental Parameters",
    130312: "Temperature (veraltet)",
    130313: "Humidity",
    130314: "Actual Pressure",
    130316: "Temperature, Extended Range",
}

DEVICE_CLASS = {
    25: "Internetwork Device",
    30: "Electrical Distribution",
    35: "Electrical Generation",
    40: "Steering and Control",
    50: "Propulsion",
    60: "Navigation",
    70: "Communication",
    75: "Sensor Communication Interface",
    80: "Instrumentation/General",
    85: "External Environment",
    90: "Internal Environment",
    100: "Deck + Cargo",
    120: "Display",
    125: "Entertainment",
}


def pgn_name(pgn):
    return PGN_NAMES.get(pgn, "")


class Scanner(object):
    def __init__(self, channel):
        # channel=None: kein Socket. Nur fuer den Selbsttest, der die
        # Auswertung mit aufgezeichneten Frames fuettert.
        self.sock = None
        if channel:
            self.sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW,
                                      n2k.CAN_RAW)
            self.sock.bind((channel,))
            self.sock.settimeout(0.5)
        self.fp = n2k.FastPacket()

        self.nodes = OrderedDict()      # src -> claim dict
        self.products = {}              # src -> Modellname
        self.install = {}               # src -> Installation Description 1
        self.traffic = Counter()        # (src, pgn) -> Anzahl
        self.measurements = OrderedDict()   # (src, pgn, instanz, quelle) -> letzter Satz

    def run(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                frame = self.sock.recv(16)
            except socket.timeout:
                continue
            except OSError as e:
                if e.errno == errno.EAGAIN:
                    continue
                raise
            if len(frame) < 16:
                continue
            cid, dlc, data = struct.unpack(n2k.CAN_FRAME_FMT, frame)
            if not cid & n2k.CAN_EFF_FLAG:
                continue
            self.feed(cid & n2k.CAN_EFF_MASK, data[:dlc])

    def feed(self, cid, data):
        pgn, _pri, src, _dst = n2k.decode_id(cid)
        self.traffic[(src, pgn)] += 1

        if pgn in n2k.FASTPACKET_PGNS:
            payload = self.fp.feed(pgn, src, data)
            if payload is None:
                return
        else:
            payload = bytes(data)

        if pgn == n2k.PGN_ISO_ADDRESS_CLAIM:
            d = n2k.decode_address_claim(payload)
            if d:
                self.nodes[src] = d
        elif pgn == n2k.PGN_PRODUCT_INFORMATION:
            d = n2k.decode_product_information(payload)
            if d and d.get("model_id"):
                self.products[src] = d["model_id"]
        elif pgn == n2k.PGN_CONFIGURATION_INFO:
            f = n2k.decode_configuration_info(payload)
            if f and f[0]:
                self.install[src] = f[0]
        elif pgn in n2k.TEMPERATURE_PGNS:
            for d in n2k.decode_temperature_message(pgn, payload) or []:
                key = (src, pgn, d["instance"], d.get("source", 0))
                self.measurements[key] = d


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--channel", default="can0",
                   help="SocketCAN-Schnittstelle (default: can0)")
    p.add_argument("--seconds", type=float, default=35.0,
                   help="Hoerdauer (default: 35 - lang genug fuer die "
                        "Address Claims, die der Treiber alle 30 s abfragt)")
    p.add_argument("--with-computed", action="store_true",
                   help="berechnete Quellen mitzaehlen, wie der Treiber "
                        "mit derselben Option")
    args = p.parse_args()

    print("Hoere %.0f s auf %s mit ...\n" % (args.seconds, args.channel))
    s = Scanner(args.channel)
    try:
        s.run(args.seconds)
    except KeyboardInterrupt:
        print()

    # ---- Knoten --------------------------------------------------------
    print("== Knoten am Bus ==")
    if not s.nodes:
        print("   keine Address Claims gehoert.")
        print("   Laeuft der Treiber? Er fragt sie alle 30 s ab. Sonst:")
        print("   cansend %s 18EAFFFE#00EE00" % args.channel)
    else:
        print("   Adr  NAME              Unique   MFR   Inst  Func  Klasse")
        for src in sorted(s.nodes):
            d = s.nodes[src]
            label = s.install.get(src) or s.products.get(src) or ""
            print("   %3d  %016X %8d  %4d  %4d  %4d  %-3d %s"
                  % (src, d["name"], d["unique"], d["mfr"],
                     (d["name"] >> 32) & 0xFF, d["function"], d["cls"],
                     DEVICE_CLASS.get(d["cls"], "")))
            if label:
                print("        %s" % label)

        # Doppelte NAMEs sind ein Busfehler und der haeufigste Grund
        # dafuer, dass baugleiche Geraete zu einem verschmelzen.
        by_name = {}
        for src, d in s.nodes.items():
            by_name.setdefault(d["name"], []).append(src)
        dupes = {n: a for n, a in by_name.items() if len(a) > 1}
        if dupes:
            print()
            for name, addrs in dupes.items():
                print("   ACHTUNG: NAME %016X wird von den Adressen %s "
                      "benutzt." % (name, ", ".join(str(a) for a in addrs)))
                print("            Der Treiber kann sie nicht auseinander"
                      "halten (siehe README).")

    # ---- Verkehr -------------------------------------------------------
    print("\n== Gesendete PGNs ==")
    if not s.traffic:
        print("   gar nichts empfangen. Falsche Schnittstelle oder Bitrate?")
    else:
        print("   Adr  PGN      Anzahl  Bedeutung")
        for (src, pgn), n in sorted(s.traffic.items()):
            mark = " <-- Temperatur" if pgn in n2k.TEMPERATURE_PGNS else ""
            print("   %3d  %-7d  %5d  %s%s" % (src, pgn, n, pgn_name(pgn), mark))

    # ---- Messungen -----------------------------------------------------
    print("\n== Temperaturmessungen ==")
    if not s.measurements:
        print("   keine. Kein Geraet am Bus sendet 130310/130311/130312/")
        print("   130313/130314/130316 - dann kann auch der Treiber nichts")
        print("   anlegen. Pruefe Firmware und Sendeintervall des Sensors.")
    else:
        print("   Adr  PGN     Inst  Quelle                 Wert")
        for (src, pgn, inst, source) in sorted(s.measurements):
            d = s.measurements[(src, pgn, inst, source)]
            bits = []
            if d.get("temperature") is not None:
                bits.append("%.2f °C" % d["temperature"])
            if d.get("humidity") is not None:
                bits.append("%.1f %%" % d["humidity"])
            if d.get("pressure") is not None:
                bits.append("%.0f hPa" % d["pressure"])
            print("   %3d  %-6d  %3d   %-2d %-18s %s"
                  % (src, pgn, inst, source, n2k.source_name(source),
                     ", ".join(bits) or "(leer)"))

    # ---- Was der Treiber daraus macht ----------------------------------
    print("\n== Was der Treiber daraus machen wuerde ==")
    services = OrderedDict()
    skipped = []
    seen_ext = set()

    for (src, pgn, inst, source) in sorted(s.measurements):
        if pgn == n2k.PGN_TEMPERATURE_EXT:
            seen_ext.add((src, inst, source))

    for (src, pgn, inst, source) in sorted(s.measurements):
        if pgn in (n2k.PGN_HUMIDITY, n2k.PGN_ACTUAL_PRESSURE):
            continue                    # haengt sich an eine Temperatur
        if source in n2k.COMPUTED_SOURCES and not args.with_computed:
            skipped.append((src, inst, source,
                            "berechnete Groesse, ohne --with-computed aus"))
            continue
        if pgn == n2k.PGN_TEMPERATURE_OLD and (src, inst, source) in seen_ext:
            skipped.append((src, inst, source,
                            "130316 liefert dasselbe feiner aufgeloest"))
            continue
        node = s.nodes.get(src)
        if node is None:
            skipped.append((src, inst, source,
                            "kein Address Claim gehoert - ohne NAME legt "
                            "der Treiber nichts an"))
            continue
        sid = "n2ktemp_%016X_%d_%d" % (node["name"], inst, source)
        services.setdefault(sid, (src, inst, source))

    if services:
        for sid, (src, inst, source) in services.items():
            print("   %s" % sid)
            print("        Adresse %d, Instanz %d, %s -> /TemperatureType %d"
                  % (src, inst, n2k.source_name(source),
                     n2k.source_to_victron_type(source)))
    else:
        print("   keine.")

    if skipped:
        print("\n   Verworfen:")
        for src, inst, source, why in skipped:
            print("   Adresse %d, Instanz %d, %s: %s"
                  % (src, inst, n2k.source_name(source), why))

    print("\n== Ergebnis ==")
    print("   %d Messstelle(n) -> %d Dienst(e)"
          % (len(s.measurements), len(services)))
    print("\n   Zum Vergleich, was wirklich auf dem D-Bus steht:")
    print("   dbus -y | grep temperature")
    return 0


if __name__ == "__main__":
    sys.exit(main())
