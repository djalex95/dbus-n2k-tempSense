#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests der NMEA-2000-Schicht des Temperaturtreibers. Laeuft ohne
CAN-Hardware, ohne D-Bus und ohne Venus OS - nur stdlib.

    python3 test_n2k_can.py
"""

import struct
import sys

import n2k_can as n2k

fails = 0
checks = 0


def check(cond, what):
    global fails, checks
    checks += 1
    if not cond:
        fails += 1
        print("  FAIL %s" % what)


def eq(a, b, what):
    global fails, checks
    checks += 1
    if a != b:
        fails += 1
        print("  FAIL %s: %r != %r" % (what, a, b))


def close(a, b, what, tol=0.005):
    global fails, checks
    checks += 1
    if a is None or abs(a - b) > tol:
        fails += 1
        print("  FAIL %s: %r != %r" % (what, a, b))


def section(s):
    print("\n== %s ==" % s)


def k001(celsius):
    """°C -> Rohwert in 0,001 K."""
    return int(round((celsius + n2k.KELVIN) * 1000))


def k01(celsius):
    return int(round((celsius + n2k.KELVIN) * 100))


# --------------------------------------------------------------------------
section("CAN-ID")

eq(n2k.encode_id(60928, 6, 0x15, 0xFF), 0x18EEFF15, "60928 -> ID")
eq(n2k.encode_id(59904, 6, 0x15, 0x21), 0x18EA2115, "59904 an 0x21 -> ID")
eq(n2k.encode_id(126993, 7, 0x15, 0xFF), 0x1DF01115, "126993 -> ID")

for pgn in (59392, 59904, 60928, 126208, 126993, 126996,
            130310, 130311, 130312, 130313, 130314, 130316):
    cid = n2k.encode_id(pgn, 5, 0x2A, 0x33)
    back, pri, src, dst = n2k.decode_id(cid)
    eq(back, pgn, "Rundlauf PGN %d" % pgn)
    eq(pri, 5, "Rundlauf Prio")
    eq(src, 0x2A, "Rundlauf Quelle")
    eq(dst, 0x33 if n2k.pgn_is_pdu1(pgn) else 0xFF, "Rundlauf Ziel")
    check(cid >> 29 == 0, "ID passt in 29 Bit")

check(not n2k.pgn_is_pdu1(130316), "130316 ist PDU2")
check(n2k.pgn_is_pdu1(59904), "59904 ist PDU1")

# Alle Temperatur-PGNs sind Single Frame - kaeme eine davon
# versehentlich in die Fast-Packet-Liste, wuerde der Treiber nie einen
# einzigen Messwert sehen.
for pgn in n2k.TEMPERATURE_PGNS:
    check(pgn not in n2k.FASTPACKET_PGNS, "PGN %d nicht Fast Packet" % pgn)

# --------------------------------------------------------------------------
section("130316 Temperature Extended Range")

raw = k001(21.5)
eq(raw, 294650, "21,5 °C -> 294650 (0,001 K)")
p = bytes([0x00, 3, n2k.TEMP_SOURCE_INSIDE]) + \
    raw.to_bytes(3, "little") + b"\xff\xff"
d = n2k.decode_temperature_extended(p)
eq(d["instance"], 3, "Instanz")
eq(d["source"], n2k.TEMP_SOURCE_INSIDE, "Quelle")
close(d["temperature"], 21.5, "Temperatur")
eq(d["set_temperature"], None, "Solltemperatur nicht verfuegbar")

# Abgastemperatur - genau der Bereich, an dem 130312 scheitert.
p = bytes([0, 0, n2k.TEMP_SOURCE_EXHAUST_GAS]) + \
    k001(520.0).to_bytes(3, "little") + b"\xff\xff"
close(n2k.decode_temperature_extended(p)["temperature"], 520.0, "520 °C")

# Minusgrade
p = bytes([0, 1, n2k.TEMP_SOURCE_FREEZER]) + \
    k001(-18.0).to_bytes(3, "little") + b"\xff\xff"
close(n2k.decode_temperature_extended(p)["temperature"], -18.0, "-18 °C")

# "nicht verfuegbar" und "ausserhalb des Bereichs" sind KEINE Messwerte
for bad in (b"\xff\xff\xff", b"\xfe\xff\xff"):
    p = bytes([0, 0, 2]) + bad + b"\xff\xff"
    eq(n2k.decode_temperature_extended(p)["temperature"], None,
       "Rohwert %s -> None" % bad.hex())

eq(n2k.decode_temperature_extended(b"\x00\x01"), None, "zu kurz -> None")

# Solltemperatur in 0,1 K
p = bytes([0, 0, 7]) + k001(4.0).to_bytes(3, "little") + \
    struct.pack("<H", int(round((5.0 + n2k.KELVIN) * 10)))
d = n2k.decode_temperature_extended(p)
close(d["temperature"], 4.0, "Ist 4 °C")
close(d["set_temperature"], 5.0, "Soll 5 °C", tol=0.06)

# --------------------------------------------------------------------------
section("130312 Temperature (veraltet)")

p = bytes([0x00, 2, n2k.TEMP_SOURCE_SEA]) + \
    struct.pack("<HH", k01(21.5), 0xFFFF) + b"\xff"
d = n2k.decode_temperature(p)
eq(d["instance"], 2, "Instanz")
eq(d["source"], n2k.TEMP_SOURCE_SEA, "Quelle")
close(d["temperature"], 21.5, "Temperatur")
eq(d["set_temperature"], None, "Soll nicht verfuegbar")

p = bytes([0, 0, 1]) + struct.pack("<HH", 0xFFFF, 0xFFFF) + b"\xff"
eq(n2k.decode_temperature(p)["temperature"], None, "nicht verfuegbar -> None")

# --------------------------------------------------------------------------
section("130311 Environmental Parameters")

p = bytes([0x00,
           (n2k.TEMP_SOURCE_OUTSIDE & 0x3F) | (1 << 6)]) + \
    struct.pack("<HhH", k01(18.25), int(round(55.0 / 0.004)), 1013)
d = n2k.decode_env_parameters(p)
eq(d["instance"], 0, "ohne Instanzfeld -> 0")
eq(d["source"], n2k.TEMP_SOURCE_OUTSIDE, "Temperaturquelle")
eq(d["humidity_source"], 1, "Feuchtequelle")
close(d["temperature"], 18.25, "Temperatur")
close(d["humidity"], 55.0, "Feuchte", tol=0.01)
eq(d["pressure"], 1013, "Druck in hPa")

# Quellenfeld ist 6 Bit - die oberen beiden Bit gehoeren der Feuchte.
p = bytes([0, 0x3F | (3 << 6)]) + struct.pack("<HhH", k01(0.0), 0, 1000)
d = n2k.decode_env_parameters(p)
eq(d["source"], 0x3F, "6-Bit-Quelle sauber maskiert")
eq(d["humidity_source"], 3, "2-Bit-Feuchtequelle sauber maskiert")

# --------------------------------------------------------------------------
section("130310 Environmental Parameters (obsolet)")

p = bytes([0x00]) + struct.pack("<HHH", k01(21.5), k01(18.0), 1013) + b"\xff"
res = n2k.decode_env_parameters_old(p)
eq(len(res), 2, "zwei Messungen aus einer Nachricht")
eq(res[0]["source"], n2k.TEMP_SOURCE_SEA, "erste ist Seewasser")
close(res[0]["temperature"], 21.5, "Wassertemperatur")
eq(res[1]["source"], n2k.TEMP_SOURCE_OUTSIDE, "zweite ist Aussenluft")
close(res[1]["temperature"], 18.0, "Lufttemperatur")
eq(res[1]["pressure"], 1013, "Druck haengt an der Aussenluft")

# Nur Wasser bestueckt -> nur eine Messung
p = bytes([0x00]) + struct.pack("<HHH", k01(21.5), 0xFFFF, 0xFFFF) + b"\xff"
res = n2k.decode_env_parameters_old(p)
eq(len(res), 1, "nur Wasser -> eine Messung")

p = bytes([0x00]) + struct.pack("<HHH", 0xFFFF, 0xFFFF, 0xFFFF) + b"\xff"
eq(n2k.decode_env_parameters_old(p), None, "nichts bestueckt -> None")

# --------------------------------------------------------------------------
section("130313 Feuchte / 130314 Druck")

p = bytes([0x00, 4, 0]) + struct.pack("<hh", int(round(48.0 / 0.004)), 0x7FFF)
d = n2k.decode_humidity(p)
eq(d["instance"], 4, "Instanz")
close(d["humidity"], 48.0, "Feuchte", tol=0.01)

p = bytes([0x00, 0, 0]) + struct.pack("<h", 0x7FFF) + b"\xff\xff\xff"
eq(n2k.decode_humidity(p)["humidity"], None, "nicht verfuegbar -> None")

# 0,1 Pa im Rohwert, hPa auf dem D-Bus: 1013 hPa = 101300 Pa = 1013000
p = bytes([0x00, 4, 0]) + struct.pack("<i", 1013000) + b"\xff"
d = n2k.decode_actual_pressure(p)
eq(d["instance"], 4, "Instanz")
close(d["pressure"], 1013.0, "Druck in hPa", tol=0.01)

p = bytes([0x00, 0, 0]) + struct.pack("<i", 0x7FFFFFFF) + b"\xff"
eq(n2k.decode_actual_pressure(p)["pressure"], None, "nicht verfuegbar -> None")

# --------------------------------------------------------------------------
section("decode_temperature_message")

p = bytes([0, 0, n2k.TEMP_SOURCE_ENGINE_ROOM]) + \
    k001(63.0).to_bytes(3, "little") + b"\xff\xff"
res = n2k.decode_temperature_message(n2k.PGN_TEMPERATURE_EXT, p)
eq(len(res), 1, "immer eine Liste")
eq(res[0]["pgn"], n2k.PGN_TEMPERATURE_EXT, "PGN wird mitgegeben")
eq(n2k.decode_temperature_message(127500, p), None, "fremde PGN -> None")

# --------------------------------------------------------------------------
section("Quellen und Victron-Typen")

eq(n2k.source_to_victron_type(n2k.TEMP_SOURCE_REFRIGERATOR), 1, "Kuehlschrank")
eq(n2k.source_to_victron_type(n2k.TEMP_SOURCE_FREEZER), 6, "Gefrierschrank")
eq(n2k.source_to_victron_type(n2k.TEMP_SOURCE_OUTSIDE), 4, "Aussen")
eq(n2k.source_to_victron_type(n2k.TEMP_SOURCE_ENGINE_ROOM), 3, "Maschinenraum")
eq(n2k.source_to_victron_type(n2k.TEMP_SOURCE_HEATING), 5, "Heizung")
eq(n2k.source_to_victron_type(99), 2, "unbekannte Quelle -> generisch")

for t in n2k.TEMP_SOURCE_TO_VICTRON.values():
    check(0 <= t <= 6, "Victron-Typ %d liegt im erlaubten Bereich" % t)

eq(n2k.source_name(n2k.TEMP_SOURCE_SEA), "Seewasser", "Klartext")
check(n2k.source_name(42).startswith("Quelle"), "unbekannte Quelle benannt")

check(n2k.TEMP_SOURCE_DEW_POINT in n2k.COMPUTED_SOURCES,
      "Taupunkt gilt als berechnet")
check(n2k.TEMP_SOURCE_SEA not in n2k.COMPUTED_SOURCES,
      "Seewasser ist gemessen")

# --------------------------------------------------------------------------
section("Fast Packet")

fp = n2k.FastPacket()
payload = bytes(range(40))
for frame in n2k.fastpacket_frames(payload, 2):
    got = fp.feed(126996, 0x21, frame)
eq(got, payload, "Rundlauf 40 Byte")

fp = n2k.FastPacket()
frames = n2k.fastpacket_frames(bytes(range(40)), 1)
fp.feed(126996, 0x21, frames[0])
eq(fp.feed(126996, 0x21, frames[2]), None, "Luecke im Zaehler -> nichts")

# --------------------------------------------------------------------------
section("NAME")

a = n2k.machine_unique(salt=0)
b = n2k.machine_unique(salt=0x1A5)
check(a != b, "Salt trennt die Treiber voneinander")
check(0 <= b <= 0x1FFFFF, "Salt bleibt in 21 Bit")

name = n2k.N2kInterface._build_name(0x123, 2042)
eq(name & 0x1FFFFF, 0x123, "Unique Number im NAME")
eq((name >> 21) & 0x7FF, 2042, "Manufacturer Code im NAME")
eq((name >> 60) & 0x07, 4, "Industry Group Marine")
check(name >> 63 == 1, "arbitrary address capable")

# --------------------------------------------------------------------------
print("\n%d Pruefungen, %d Fehler" % (checks, fails))
sys.exit(1 if fails else 0)
