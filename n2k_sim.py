#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sensorsimulator fuer dbus-n2k-tempSense.

Spielt echte NMEA-2000-Frames auf eine CAN-Schnittstelle, damit sich der
Treiber ohne angeschlossene Sensoren pruefen laesst - inklusive Address
Claim und Antwort auf ISO-Requests, sonst blieben die Geraete in der
Liste namenlos.

Am Schreibtisch, mit virtuellem Bus:

    sudo modprobe vcan
    sudo ip link add dev vcan0 type vcan
    sudo ip link set up vcan0

    python3 n2k_sim.py --channel vcan0 &
    python3 dbus_n2k_tempsense.py --channel vcan0 --session-bus -d

Auf dem GX niemals auf den echten VE.Can-Port legen - dort haengen
Geraete, die auf einen fremden Address Claim reagieren.

Simuliert werden drei Knoten:
  * Adresse 30: Kombisensor, 130316 Maschinenraum + Aussen, 130311
  * Adresse 31: Kuehl-/Gefriersensor, 130316 mit zwei Instanzen
  * Adresse 32: alter Sensor, nur 130312 Seewasser + 130310

Ohne --channel wird nichts gesendet, sondern die Frames werden nur
ausgegeben (Trockenlauf).
"""

import argparse
import math
import socket
import struct
import sys
import time

import n2k_can as n2k


def build_name(unique, mfr=1234, function=170, cls=75):
    """NAME eines Sensorknotens. Class 75 = Sensor Communication
    Interface, Function 170 = Environment."""
    v = (unique & 0x1FFFFF)
    v |= (mfr & 0x7FF) << 21
    v |= function << 40
    v |= cls << 49
    v |= 4 << 60
    return v


def product_information(model, sw="1.0", serial="SIM-0001"):
    """PGN 126996, Fast Packet. Vier Textfelder zu je 32 Byte."""
    out = struct.pack("<HH", 2100, 1)
    for text in (model, sw, "1.0", serial):
        out += text.encode("latin-1", "replace")[:32].ljust(32, b"\xff")
    return out


def config_info(installation1):
    """PGN 126998, Fast Packet, drei STRING_LAU-Felder."""
    out = b""
    for text in (installation1, "", "dbus-n2k-tempSense Simulator"):
        raw = text.encode("latin-1", "replace")
        out += bytes([len(raw) + 2, 0x01]) + raw
    return out


def temp_ext(instance, source, celsius, set_celsius=None):
    """PGN 130316."""
    raw = int(round((celsius + n2k.KELVIN) * 1000)) & 0xFFFFFF
    if set_celsius is None:
        sp = 0xFFFF
    else:
        sp = int(round((set_celsius + n2k.KELVIN) * 10)) & 0xFFFF
    return bytes([0, instance, source]) + raw.to_bytes(3, "little") + \
        struct.pack("<H", sp)


def temp_old(instance, source, celsius):
    """PGN 130312."""
    raw = int(round((celsius + n2k.KELVIN) * 100)) & 0xFFFF
    return bytes([0, instance, source]) + struct.pack("<HH", raw, 0xFFFF) + b"\xff"


def env_params(source, celsius, humidity, pressure_hpa):
    """PGN 130311."""
    return bytes([0, (source & 0x3F) | (0 << 6)]) + struct.pack(
        "<HhH",
        int(round((celsius + n2k.KELVIN) * 100)) & 0xFFFF,
        int(round(humidity / 0.004)),
        int(round(pressure_hpa)))


def env_params_old(water_c, air_c, pressure_hpa):
    """PGN 130310."""
    return bytes([0]) + struct.pack(
        "<HHH",
        int(round((water_c + n2k.KELVIN) * 100)) & 0xFFFF,
        int(round((air_c + n2k.KELVIN) * 100)) & 0xFFFF,
        int(round(pressure_hpa))) + b"\xff"


class Sim(object):
    def __init__(self, channel, verbose=False):
        self.verbose = verbose
        self.sock = None
        if channel:
            self.sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, n2k.CAN_RAW)
            self.sock.bind((channel,))
            self.sock.setblocking(False)
        self.seq = 0
        self.nodes = {
            30: {"name": build_name(0x0A0001), "model": "SIM EnvSensor 3000",
                 "install": "Maschinenraum vorn"},
            31: {"name": build_name(0x0A0002), "model": "SIM FridgeProbe",
                 "install": "Kühlung"},
            32: {"name": build_name(0x0A0003, function=130), "model": "SIM OldTemp",
                 "install": ""},
        }

    # -- senden ----------------------------------------------------------
    def raw(self, can_id, data):
        line = "%08X  %s" % (can_id, bytes(data).hex(" "))
        if self.sock is None or self.verbose:
            print(line)
        if self.sock is None:
            return
        frame = struct.pack(n2k.CAN_FRAME_FMT, can_id | n2k.CAN_EFF_FLAG,
                            len(data), bytes(data).ljust(8, b"\x00"))
        try:
            self.sock.send(frame)
        except OSError as e:
            print("Sendefehler: %s" % e, file=sys.stderr)

    def send(self, pgn, payload, src, priority=5, dst=n2k.ADDR_GLOBAL):
        cid = n2k.encode_id(pgn, priority, src, dst)
        if len(payload) <= 8 and pgn not in n2k.FASTPACKET_PGNS:
            self.raw(cid, payload)
            return
        self.seq = (self.seq + 1) & 0x07
        for f in n2k.fastpacket_frames(payload, self.seq):
            self.raw(cid, f)

    def claim_all(self):
        for src, node in self.nodes.items():
            self.send(n2k.PGN_ISO_ADDRESS_CLAIM,
                      node["name"].to_bytes(8, "little"), src, priority=6)

    def answer_requests(self):
        """ISO-Requests beantworten. Ohne das bleibt der Sensor im GX
        namenlos - genau der Fehler, den man am echten Bus nicht sieht,
        weil dort jedes Geraet antwortet."""
        if self.sock is None:
            return
        while True:
            try:
                frame = self.sock.recv(16)
            except (BlockingIOError, OSError):
                return
            if len(frame) < 16:
                return
            cid, dlc, data = struct.unpack(n2k.CAN_FRAME_FMT, frame)
            if not cid & n2k.CAN_EFF_FLAG:
                continue
            pgn, _pri, src, dst = n2k.decode_id(cid & n2k.CAN_EFF_MASK)
            if src in self.nodes or pgn != n2k.PGN_ISO_REQUEST or dlc < 3:
                continue
            req = data[0] | (data[1] << 8) | (data[2] << 16)
            targets = [dst] if dst in self.nodes else list(self.nodes)
            for t in targets:
                node = self.nodes[t]
                if req == n2k.PGN_ISO_ADDRESS_CLAIM:
                    self.send(n2k.PGN_ISO_ADDRESS_CLAIM,
                              node["name"].to_bytes(8, "little"), t, priority=6)
                elif req == n2k.PGN_PRODUCT_INFORMATION:
                    self.send(n2k.PGN_PRODUCT_INFORMATION,
                              product_information(node["model"]), t, priority=6)
                elif req == n2k.PGN_CONFIGURATION_INFO and node["install"]:
                    self.send(n2k.PGN_CONFIGURATION_INFO,
                              config_info(node["install"]), t, priority=6)

    # -- Messwerte -------------------------------------------------------
    def measurements(self, t):
        wave = math.sin(t / 20.0)

        # Knoten 30: Kombisensor
        self.send(n2k.PGN_TEMPERATURE_EXT,
                  temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0 + 6 * wave), 30)
        self.send(n2k.PGN_TEMPERATURE_EXT,
                  temp_ext(1, n2k.TEMP_SOURCE_OUTSIDE, 18.0 + 3 * wave), 30)
        self.send(n2k.PGN_ENV_PARAMETERS,
                  env_params(n2k.TEMP_SOURCE_OUTSIDE, 18.0 + 3 * wave,
                             55.0 + 10 * wave, 1013 + 4 * wave), 30)

        # Knoten 31: zwei Instanzen, plus Solltemperatur
        self.send(n2k.PGN_TEMPERATURE_EXT,
                  temp_ext(0, n2k.TEMP_SOURCE_REFRIGERATOR,
                           4.5 + 1.5 * wave, set_celsius=5.0), 31)
        self.send(n2k.PGN_TEMPERATURE_EXT,
                  temp_ext(1, n2k.TEMP_SOURCE_FREEZER,
                           -18.0 + 2 * wave, set_celsius=-18.0), 31)
        self.send(n2k.PGN_HUMIDITY,
                  bytes([0, 0, 0]) + struct.pack("<hh",
                                                 int(round(72.0 / 0.004)),
                                                 0x7FFF) + b"\xff", 31)

        # Knoten 32: nur die alten PGNs
        self.send(n2k.PGN_TEMPERATURE_OLD,
                  temp_old(0, n2k.TEMP_SOURCE_SEA, 14.0 + 2 * wave), 32)
        self.send(n2k.PGN_ENV_PARAMETERS_OLD,
                  env_params_old(14.0 + 2 * wave, 17.5 + 3 * wave, 1011), 32)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--channel", default=None,
                   help="SocketCAN-Schnittstelle, z. B. vcan0. Ohne Angabe "
                        "werden die Frames nur ausgegeben.")
    p.add_argument("--interval", type=float, default=1.0,
                   help="Sendeabstand in Sekunden (default: 1.0)")
    p.add_argument("--count", type=int, default=0,
                   help="nach so vielen Runden aufhoeren (0 = endlos)")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="gesendete Frames zusaetzlich ausgeben")
    args = p.parse_args()

    sim = Sim(args.channel, args.verbose)
    sim.claim_all()

    t0 = time.monotonic()
    rounds = 0
    while True:
        sim.answer_requests()
        sim.measurements(time.monotonic() - t0)
        rounds += 1
        if args.count and rounds >= args.count:
            return
        if args.channel is None:
            return                      # Trockenlauf: eine Runde reicht
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
