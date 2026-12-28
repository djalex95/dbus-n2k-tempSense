#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NMEA-2000-Schicht fuer den Venus-OS-Temperaturtreiber.

Bewusst ohne python-can: Venus OS bringt python-can nicht mit, aber der
Kernel kann SocketCAN und Python spricht AF_CAN von Haus aus. Das hier
ist also reines stdlib.

Was drin ist:
  * 29-Bit-CAN-ID kodieren/dekodieren (ISO 11783 / J1939)
  * Fast Packet empfangen und senden
  * ISO Address Claim, damit der Treiber eine eigene, gueltige
    Quelladresse auf dem Bus hat - ohne die darf er keine ISO-Requests
    schicken, und ohne Requests bekommt er weder 60928 noch 126996
  * Die Temperatur-PGNs 130310 / 130311 / 130312 / 130313 / 130314 /
    130316 dekodieren

WICHTIG: Die PGN-Feldlayouts stammen aus der offenen Canboat-Datenbank,
nicht aus der lizenzierten NMEA-2000-Spezifikation.

Der Treiber sendet ausser Address Claim und ISO-Request nichts. Ein
Temperatursensor wird nur gelesen, nie gestellt - 130316 hat zwar ein
Feld "Set Temperature", aber das gehoert dem Geraet, das die Regelung
macht, nicht einem Anzeigegeraet.
"""

import errno
import logging
import os
import socket
import struct
import time

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Konstanten
# --------------------------------------------------------------------------
ADDR_GLOBAL = 0xFF
ADDR_NULL   = 0xFE

PGN_ISO_ACK             = 59392
PGN_ISO_REQUEST         = 59904
PGN_ISO_ADDRESS_CLAIM   = 60928
PGN_GROUP_FUNCTION      = 126208
PGN_PGN_LIST            = 126464
PGN_HEARTBEAT           = 126993
PGN_PRODUCT_INFORMATION = 126996
PGN_CONFIGURATION_INFO  = 126998

# Die Umweltdaten-PGNs. 130310 und 130312 sind in der Norm als veraltet
# markiert, werden aber weiter von reichlich Geraeten gesendet - wer sie
# ignoriert, sieht bei aelteren Sensoren gar nichts.
PGN_ENV_PARAMETERS_OLD  = 130310    # veraltet: Wasser + Aussenluft + Druck
PGN_ENV_PARAMETERS      = 130311    # Temperatur + Feuchte + Druck in einem
PGN_TEMPERATURE_OLD     = 130312    # veraltet: Temperatur, 0,01 K
PGN_HUMIDITY            = 130313    # Feuchte
PGN_ACTUAL_PRESSURE     = 130314    # Druck
PGN_TEMPERATURE_EXT     = 130316    # Temperature, Extended Range, 0,001 K

TEMPERATURE_PGNS = (
    PGN_TEMPERATURE_EXT, PGN_TEMPERATURE_OLD,
    PGN_ENV_PARAMETERS, PGN_ENV_PARAMETERS_OLD,
    PGN_HUMIDITY, PGN_ACTUAL_PRESSURE,
)

FASTPACKET_PGNS = {
    PGN_GROUP_FUNCTION, PGN_PGN_LIST,
    PGN_PRODUCT_INFORMATION, PGN_CONFIGURATION_INFO,
    130320, 130321, 130322, 130323, 130324,
    130330, 130561, 130562, 130563, 130564, 130565, 130566,
}

# SocketCAN
CAN_RAW      = 1
CAN_EFF_FLAG = 0x80000000
CAN_EFF_MASK = 0x1FFFFFFF
CAN_FRAME_FMT = "=IB3x8s"

# Nullpunkt der Kelvinskala. Alle Temperatur-PGNs liefern Kelvin.
KELVIN = 273.15

# --------------------------------------------------------------------------
# Temperature Source, das Feld "Source" in 130312 / 130316
# --------------------------------------------------------------------------
TEMP_SOURCE_SEA          = 0
TEMP_SOURCE_OUTSIDE      = 1
TEMP_SOURCE_INSIDE       = 2
TEMP_SOURCE_ENGINE_ROOM  = 3
TEMP_SOURCE_MAIN_CABIN   = 4
TEMP_SOURCE_LIVE_WELL    = 5
TEMP_SOURCE_BAIT_WELL    = 6
TEMP_SOURCE_REFRIGERATOR = 7
TEMP_SOURCE_HEATING      = 8
TEMP_SOURCE_DEW_POINT    = 9
TEMP_SOURCE_WIND_CHILL_A = 10
TEMP_SOURCE_WIND_CHILL_T = 11
TEMP_SOURCE_HEAT_INDEX   = 12
TEMP_SOURCE_FREEZER      = 13
TEMP_SOURCE_EXHAUST_GAS  = 14
TEMP_SOURCE_SHAFT_SEAL   = 15

TEMP_SOURCE_NAMES = {
    TEMP_SOURCE_SEA:          "Seewasser",
    TEMP_SOURCE_OUTSIDE:      "Aussen",
    TEMP_SOURCE_INSIDE:       "Innen",
    TEMP_SOURCE_ENGINE_ROOM:  "Maschinenraum",
    TEMP_SOURCE_MAIN_CABIN:   "Salon",
    TEMP_SOURCE_LIVE_WELL:    "Hälterbecken",
    TEMP_SOURCE_BAIT_WELL:    "Köderbecken",
    TEMP_SOURCE_REFRIGERATOR: "Kühlschrank",
    TEMP_SOURCE_HEATING:      "Heizung",
    TEMP_SOURCE_DEW_POINT:    "Taupunkt",
    TEMP_SOURCE_WIND_CHILL_A: "Windchill (scheinbar)",
    TEMP_SOURCE_WIND_CHILL_T: "Windchill (theoretisch)",
    TEMP_SOURCE_HEAT_INDEX:   "Hitzeindex",
    TEMP_SOURCE_FREEZER:      "Gefrierschrank",
    TEMP_SOURCE_EXHAUST_GAS:  "Abgas",
    TEMP_SOURCE_SHAFT_SEAL:   "Wellendichtung",
}

# Quellen, die keine Messung sind, sondern eine Rechnung aus anderen
# Messwerten. Als eigener "Sensor" im GX sind sie meist nur Ballast,
# darum standardmaessig aus (siehe --with-computed).
COMPUTED_SOURCES = frozenset((
    TEMP_SOURCE_DEW_POINT, TEMP_SOURCE_WIND_CHILL_A,
    TEMP_SOURCE_WIND_CHILL_T, TEMP_SOURCE_HEAT_INDEX,
))

# Abbildung auf /TemperatureType von Venus OS:
#   0 Batterie | 1 Kuehlschrank | 2 Generisch | 3 Raum | 4 Aussen
#   5 Warmwasserbereiter | 6 Gefrierschrank
# Venus kennt nur diese sieben - fuer Abgas oder Wellendichtung gibt es
# nichts Passendes, die landen auf "Generisch".
TEMP_SOURCE_TO_VICTRON = {
    TEMP_SOURCE_SEA:          2,
    TEMP_SOURCE_OUTSIDE:      4,
    TEMP_SOURCE_INSIDE:       3,
    TEMP_SOURCE_ENGINE_ROOM:  3,
    TEMP_SOURCE_MAIN_CABIN:   3,
    TEMP_SOURCE_LIVE_WELL:    2,
    TEMP_SOURCE_BAIT_WELL:    2,
    TEMP_SOURCE_REFRIGERATOR: 1,
    TEMP_SOURCE_HEATING:      5,
    TEMP_SOURCE_DEW_POINT:    4,
    TEMP_SOURCE_WIND_CHILL_A: 4,
    TEMP_SOURCE_WIND_CHILL_T: 4,
    TEMP_SOURCE_HEAT_INDEX:   4,
    TEMP_SOURCE_FREEZER:      6,
    TEMP_SOURCE_EXHAUST_GAS:  2,
    TEMP_SOURCE_SHAFT_SEAL:   2,
}

VICTRON_TYPE_GENERIC = 2


def source_name(source):
    return TEMP_SOURCE_NAMES.get(source, "Quelle %d" % source)


def source_to_victron_type(source):
    return TEMP_SOURCE_TO_VICTRON.get(source, VICTRON_TYPE_GENERIC)


# --------------------------------------------------------------------------
# CAN-ID
# --------------------------------------------------------------------------
def pgn_is_pdu1(pgn):
    """PDU1 = adressierbar. PF < 240."""
    return ((pgn >> 8) & 0xFF) < 240


def encode_id(pgn, priority, src, dst=ADDR_GLOBAL):
    pf = (pgn >> 8) & 0xFF
    if pf < 240:                       # PDU1: PS ist die Zieladresse
        pgn_field = (pgn & 0x1FF00) | (dst & 0xFF)
    else:                              # PDU2: reiner Broadcast
        pgn_field = pgn & 0x3FFFF
    return ((priority & 0x07) << 26) | ((pgn_field & 0x3FFFF) << 8) | (src & 0xFF)


def decode_id(cid):
    src = cid & 0xFF
    pri = (cid >> 26) & 0x07
    pf  = (cid >> 16) & 0xFF
    ps  = (cid >> 8) & 0xFF
    dp  = (cid >> 24) & 0x03
    if pf < 240:
        return ((dp << 16) | (pf << 8)), pri, src, ps
    return ((dp << 16) | (pf << 8) | ps), pri, src, ADDR_GLOBAL


# --------------------------------------------------------------------------
# Fast Packet
# --------------------------------------------------------------------------
class FastPacket(object):
    """Setzt Fast-Packet-Nachrichten wieder zusammen.

    Ein Slot je (PGN, Quelle). Bricht ab, sobald der Framezaehler nicht
    lueckenlos hochzaehlt - lieber nichts liefern als Bruchstuecke.
    """

    TIMEOUT = 0.75

    def __init__(self):
        self.slots = {}

    def feed(self, pgn, src, data, now=None):
        if not data:
            return None
        now = now if now is not None else time.monotonic()
        key = (pgn, src)
        b0 = data[0]

        if (b0 & 0x1F) == 0:
            if len(data) < 2:
                return None
            total = data[1]
            buf = bytearray(data[2:2 + total])
            if len(buf) >= total:
                self.slots.pop(key, None)
                return bytes(buf[:total])
            self.slots[key] = [total, buf, b0, now]
            return None

        slot = self.slots.get(key)
        if slot is None:
            return None
        total, buf, last, t0 = slot
        if now - t0 > self.TIMEOUT or ((last + 1) & 0xFF) != b0:
            del self.slots[key]
            return None
        need = total - len(buf)
        buf += data[1:1 + min(7, need)]
        slot[2] = b0
        if len(buf) >= total:
            del self.slots[key]
            return bytes(buf[:total])
        return None

    def expire(self, now=None):
        now = now if now is not None else time.monotonic()
        for key in [k for k, v in self.slots.items() if now - v[3] > self.TIMEOUT]:
            del self.slots[key]


def fastpacket_frames(payload, seq):
    """Zerlegt eine Nutzlast in 8-Byte-CAN-Frames."""
    out = []
    seq = (seq & 0x07) << 5
    first = bytes([seq, len(payload)]) + payload[:6]
    out.append(first.ljust(8, b"\xff"))
    off, idx = 6, 1
    while off < len(payload):
        chunk = payload[off:off + 7]
        out.append((bytes([seq | idx]) + chunk).ljust(8, b"\xff"))
        off += 7
        idx += 1
    return out


# --------------------------------------------------------------------------
# Rohwerte -> physikalische Groessen
#
# In NMEA 2000 heisst der hoechste Rohwert "nicht verfuegbar" und der
# zweithoechste "ausserhalb des Messbereichs". Beides ist kein Messwert,
# beides wird hier zu None. Genau das ist der Unterschied zwischen einem
# leeren Feld im GUI und einer angezeigten Temperatur von 1650 °C.
# --------------------------------------------------------------------------
def _u16(p, o):
    v = p[o] | (p[o + 1] << 8)
    return None if v >= 0xFFFE else v


def _u24(p, o):
    v = p[o] | (p[o + 1] << 8) | (p[o + 2] << 16)
    return None if v >= 0xFFFFFE else v


def _s16(p, o):
    v = p[o] | (p[o + 1] << 8)
    if v >= 0x7FFE:                    # 0x7FFF frei, 0x7FFE ausserhalb
        return None
    return v - 0x10000 if v & 0x8000 else v


def _s32(p, o):
    v = struct.unpack_from("<i", p, o)[0]
    return None if v >= 0x7FFFFFFE else v


def _kelvin_001(raw):
    """Rohwert in 0,001 K -> °C."""
    return None if raw is None else round(raw * 0.001 - KELVIN, 3)


def _kelvin_01(raw):
    """Rohwert in 0,1 K -> °C."""
    return None if raw is None else round(raw * 0.1 - KELVIN, 2)


def _kelvin_(raw):
    """Rohwert in 0,01 K -> °C."""
    return None if raw is None else round(raw * 0.01 - KELVIN, 2)


def _humidity(raw):
    """Rohwert in 0,004 % -> %."""
    return None if raw is None else round(raw * 0.004, 2)


# --------------------------------------------------------------------------
# PGN-Codecs
# --------------------------------------------------------------------------
def decode_temperature_extended(p):
    """PGN 130316, 8 Byte, Temperature Extended Range.

    Byte 0 SID | 1 Instance | 2 Source
    Byte 3..5 Ist-Temperatur, uint24 LE, 0,001 K
    Byte 6..7 Soll-Temperatur, uint16 LE, 0,1 K

    Die bevorzugte Variante: 0,001 K Aufloesung und ein Bereich, der auch
    Abgastemperaturen abdeckt. 130312 kann beides nicht.
    """
    if len(p) < 8:
        return None
    return {
        "pgn": PGN_TEMPERATURE_EXT,
        "instance": p[1],
        "source": p[2],
        "temperature": _kelvin_001(_u24(p, 3)),
        "set_temperature": _kelvin_01(_u16(p, 6)),
    }


def decode_temperature(p):
    """PGN 130312, 8 Byte, veraltet aber weit verbreitet.

    Byte 0 SID | 1 Instance | 2 Source
    Byte 3..4 Ist-Temperatur, uint16 LE, 0,01 K
    Byte 5..6 Soll-Temperatur, uint16 LE, 0,01 K
    Byte 7    reserviert

    Der Messbereich endet bei rund 382 °C - fuer Abgas zu wenig, darum
    hat die Norm 130316 nachgeschoben.
    """
    if len(p) < 7:
        return None
    return {
        "pgn": PGN_TEMPERATURE_OLD,
        "instance": p[1],
        "source": p[2],
        "temperature": _kelvin_(_u16(p, 3)),
        "set_temperature": _kelvin_(_u16(p, 5)),
    }


def decode_env_parameters(p):
    """PGN 130311, 8 Byte, Environmental Parameters.

    Byte 0    SID
    Byte 1    Temperature Source (Bit 0..5) | Humidity Source (Bit 6..7)
    Byte 2..3 Temperatur, uint16 LE, 0,01 K
    Byte 4..5 Feuchte, int16 LE, 0,004 %
    Byte 6..7 Luftdruck, uint16 LE, in hPa

    Hat kein Instance-Feld. Der Treiber setzt die Instanz darum auf 0 -
    das ist kein Ratespiel, sondern der Grund, warum ein Sensor, der
    zusaetzlich 130316 mit Instanz 0 sendet, sauber zu einem einzigen
    Geraet zusammenfaellt statt doppelt aufzutauchen.
    """
    if len(p) < 8:
        return None
    return {
        "pgn": PGN_ENV_PARAMETERS,
        "instance": 0,
        "source": p[1] & 0x3F,
        "humidity_source": (p[1] >> 6) & 0x03,
        "temperature": _kelvin_(_u16(p, 2)),
        "humidity": _humidity(_s16(p, 4)),
        "pressure": _u16(p, 6),
    }


def decode_env_parameters_old(p):
    """PGN 130310, 8 Byte, veraltete Umweltdaten.

    Byte 0    SID
    Byte 1..2 Wassertemperatur, uint16 LE, 0,01 K
    Byte 3..4 Aussenlufttemperatur, uint16 LE, 0,01 K
    Byte 5..6 Luftdruck, uint16 LE, in hPa

    Zwei Temperaturen in einer Nachricht, ohne Instanz und ohne
    Quellenfeld. Wird darum in zwei Messungen aufgeteilt: Seewasser und
    Aussen - genau die Quellen, die die Felder bedeuten.
    """
    if len(p) < 7:
        return None
    out = []
    water = _kelvin_(_u16(p, 1))
    air = _kelvin_(_u16(p, 3))
    pressure = _u16(p, 5)
    if water is not None:
        out.append({"pgn": PGN_ENV_PARAMETERS_OLD, "instance": 0,
                    "source": TEMP_SOURCE_SEA, "temperature": water})
    if air is not None:
        out.append({"pgn": PGN_ENV_PARAMETERS_OLD, "instance": 0,
                    "source": TEMP_SOURCE_OUTSIDE, "temperature": air,
                    "pressure": pressure})
    return out or None


def decode_humidity(p):
    """PGN 130313, 8 Byte.

    Byte 0 SID | 1 Instance | 2 Source
    Byte 3..4 Ist-Feuchte, int16 LE, 0,004 %
    Byte 5..6 Soll-Feuchte, int16 LE, 0,004 %

    Das Quellenfeld ist eine EIGENE Aufzaehlung (0 innen, 1 aussen), es
    hat mit der Temperature Source nichts zu tun. Deshalb ordnet der
    Treiber Feuchte ueber die Instanz zu, nicht ueber die Quelle.
    """
    if len(p) < 5:
        return None
    return {
        "pgn": PGN_HUMIDITY,
        "instance": p[1],
        "source": p[2],
        "humidity": _humidity(_s16(p, 3)),
    }


def decode_actual_pressure(p):
    """PGN 130314, 8 Byte.

    Byte 0 SID | 1 Instance | 2 Source
    Byte 3..6 Druck, int32 LE, 0,1 Pa

    0,1 Pa klingt absurd fein, steht aber so in der Datenbank - die PGN
    deckt auch Oel- und Hydraulikdruecke ab. Umgerechnet wird in hPa,
    weil Venus OS /Pressure in hPa erwartet.
    """
    if len(p) < 7:
        return None
    raw = _s32(p, 3)
    return {
        "pgn": PGN_ACTUAL_PRESSURE,
        "instance": p[1],
        "source": p[2],
        "pressure": None if raw is None else round(raw / 1000.0, 2),
    }


def decode_address_claim(p):
    if len(p) < 8:
        return None
    v = int.from_bytes(p[:8], "little")
    return {
        "name": v,
        "unique": v & 0x1FFFFF,
        "mfr": (v >> 21) & 0x7FF,
        "function": (v >> 40) & 0xFF,
        "cls": (v >> 49) & 0x7F,
        "industry": (v >> 60) & 0x07,
    }


def _str_lau(p, o):
    """STRING_LAU: [Laenge inkl. sich selbst und Typbyte][Typ][Zeichen]."""
    if o + 2 > len(p):
        return None, o
    ln = p[o]
    if ln < 2 or o + ln > len(p):
        return None, o
    raw = p[o + 2:o + ln]
    if p[o + 1] == 0:                       # UCS-2
        raw = raw[::2]
    # Auch ein NUL mitten im Text beendet ihn - der D-Bus lehnt es ab.
    return raw.strip(b"\x00").split(b"\x00")[0].decode("latin-1", "replace"), o + ln


def decode_product_information(p):
    if len(p) < 10:
        return None
    d = {"n2k_version": struct.unpack_from("<H", p, 0)[0],
         "product_code": struct.unpack_from("<H", p, 2)[0]}
    # 4 Felder a 32 Byte, mit 0xFF, 0x00 oder Leerzeichen aufgefuellt (NUL killt den D-Bus)
    fields = []
    for i in range(4):
        o = 4 + i * 32
        raw = p[o:o + 32]
        fields.append(raw.split(b"\xff")[0].split(b"\x00")[0].decode("latin-1", "replace").strip())
    d["model_id"], d["sw_version"], d["model_version"], d["serial"] = fields
    return d


def decode_configuration_info(p):
    out, o = [], 0
    for _ in range(3):
        txt, o2 = _str_lau(p, o)
        if txt is None:
            break
        out.append(txt)
        o = o2
    return out


def decode_temperature_message(pgn, payload):
    """Eine der Umwelt-PGNs -> Liste von Messungen.

    Immer eine Liste, auch bei einem einzigen Ergebnis: 130310 traegt
    zwei Messungen in einer Nachricht, und der Aufrufer soll nicht zwei
    Faelle unterscheiden muessen.
    """
    if pgn == PGN_TEMPERATURE_EXT:
        d = decode_temperature_extended(payload)
    elif pgn == PGN_TEMPERATURE_OLD:
        d = decode_temperature(payload)
    elif pgn == PGN_ENV_PARAMETERS:
        d = decode_env_parameters(payload)
    elif pgn == PGN_HUMIDITY:
        d = decode_humidity(payload)
    elif pgn == PGN_ACTUAL_PRESSURE:
        d = decode_actual_pressure(payload)
    elif pgn == PGN_ENV_PARAMETERS_OLD:
        return decode_env_parameters_old(payload)
    else:
        return None
    return [d] if d else None


# --------------------------------------------------------------------------
# Knoten auf dem Bus
# --------------------------------------------------------------------------
class N2kInterface(object):
    """Eigene Adresse auf dem Bus, RX-Verteilung, TX mit Fast Packet.

    Auch ein Treiber, der nur mitliest, beansprucht hier eine Adresse.
    Nicht aus Prinzip: er muss 60928 und 126996 anfragen koennen, sonst
    heissen die Sensoren in der Geraeteliste dauerhaft "NMEA 2000
    Temperatursensor" statt nach ihrem Modell. Und ein Knoten, der ohne
    Claim sendet, ist auf einem NMEA-2000-Bus schlicht falsch.
    """

    CLAIM_TIMEOUT = 0.25

    def __init__(self, channel="can0", preferred_address=201,
                 unique_number=None, manufacturer_code=2042):
        self.channel = channel
        self.address = preferred_address & 0xFF
        self._preferred = self.address
        self._claimed = False
        self._claim_started = 0.0
        self._tried = set()
        self._seq = 0
        self._fp = FastPacket()
        self._handlers = []

        uniq = unique_number if unique_number is not None else machine_unique()
        self.name = self._build_name(uniq, manufacturer_code)

        self.sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, CAN_RAW)
        self.sock.bind((channel,))
        self.sock.setblocking(False)

    # -- NAME ------------------------------------------------------------
    @staticmethod
    def _build_name(unique, mfr):
        """64-Bit NAME. Class 130 = Internetwork Device, Function 130 =
        Gateway - das ist der Treiber tatsaechlich: eine Bruecke zwischen
        D-Bus und CAN."""
        v = (unique & 0x1FFFFF)
        v |= (mfr & 0x7FF) << 21
        v |= 0 << 32                    # Device Instance Lower
        v |= 0 << 35                    # Device Instance Upper
        v |= 130 << 40                  # Device Function: Gateway
        v |= 0 << 48                    # spare
        v |= 25 << 49                   # Device Class: Internetwork Device
        v |= 0 << 56                    # System Instance
        v |= 4 << 60                    # Industry Group: Marine
        v |= 1 << 63                    # arbitrary address capable
        return v

    # -- Senden ----------------------------------------------------------
    def _raw_send(self, can_id, data):
        frame = struct.pack(CAN_FRAME_FMT, can_id | CAN_EFF_FLAG,
                            len(data), bytes(data).ljust(8, b"\x00"))
        try:
            self.sock.send(frame)
            return True
        except OSError as e:
            if e.errno in (errno.ENOBUFS, errno.EAGAIN):
                log.warning("CAN-Sendepuffer voll, Frame verworfen")
            else:
                log.error("CAN-Sendefehler: %s", e)
            return False

    def send(self, pgn, payload, priority=6, dst=ADDR_GLOBAL, force=False):
        if not self._claimed and not force:
            log.debug("noch keine Adresse, %s nicht gesendet", pgn)
            return False
        cid = encode_id(pgn, priority, self.address, dst)
        if len(payload) <= 8 and pgn not in FASTPACKET_PGNS:
            return self._raw_send(cid, payload)
        self._seq = (self._seq + 1) & 0x07
        ok = True
        for f in fastpacket_frames(payload, self._seq):
            ok = self._raw_send(cid, f) and ok
        return ok

    def request(self, pgn, dst=ADDR_GLOBAL):
        """ISO-Request auf eine PGN."""
        return self.send(PGN_ISO_REQUEST, pgn.to_bytes(4, "little")[:3],
                         priority=6, dst=dst)

    # -- Address Claim ---------------------------------------------------
    def start(self):
        self._claimed = False
        self._tried = set()
        self._send_claim()

    def _send_claim(self):
        self._claim_started = time.monotonic()
        self._tried.add(self.address)
        self._raw_send(encode_id(PGN_ISO_ADDRESS_CLAIM, 6, self.address,
                                 ADDR_GLOBAL),
                       self.name.to_bytes(8, "little"))

    def _next_address(self):
        for a in list(range(self._preferred, 252)) + list(range(0, self._preferred)):
            if a not in self._tried:
                return a
        return None

    def tick(self):
        """Regelmaessig aufrufen. Schliesst den Claim ab."""
        self._fp.expire()
        if not self._claimed and \
                time.monotonic() - self._claim_started >= self.CLAIM_TIMEOUT:
            self._claimed = True
            log.info("Adresse %d beansprucht (NAME 0x%016X)",
                     self.address, self.name)

    @property
    def claimed(self):
        return self._claimed

    # -- Empfangen -------------------------------------------------------
    def add_handler(self, fn):
        """fn(pgn, src, dst, priority, payload)"""
        self._handlers.append(fn)

    def fileno(self):
        return self.sock.fileno()

    def read_ready(self):
        """Alles lesen, was im Socket liegt. Aus dem GLib-Watch aufrufen."""
        while True:
            try:
                frame = self.sock.recv(16)
            except BlockingIOError:
                return
            except OSError as e:
                if e.errno == errno.EAGAIN:
                    return
                log.error("CAN-Lesefehler: %s", e)
                return
            if len(frame) < 16:
                return
            cid, dlc, data = struct.unpack(CAN_FRAME_FMT, frame)
            if not cid & CAN_EFF_FLAG:
                continue
            self._dispatch(cid & CAN_EFF_MASK, data[:dlc])

    def _dispatch(self, cid, data):
        pgn, pri, src, dst = decode_id(cid)

        if pgn in FASTPACKET_PGNS:
            payload = self._fp.feed(pgn, src, data)
            if payload is None:
                return
        else:
            payload = bytes(data)

        # -- eigene Pflichten zuerst, danach trotzdem weiterreichen:
        #    der Treiber braucht die Claims, um Adressen auf NAMEs
        #    abzubilden.
        if pgn == PGN_ISO_ADDRESS_CLAIM:
            self._on_claim(src, payload)
        if pgn == PGN_ISO_REQUEST and len(payload) >= 3:
            req = payload[0] | (payload[1] << 8) | (payload[2] << 16)
            if req == PGN_ISO_ADDRESS_CLAIM and dst in (self.address, ADDR_GLOBAL):
                self._raw_send(
                    encode_id(PGN_ISO_ADDRESS_CLAIM, 6, self.address, ADDR_GLOBAL),
                    self.name.to_bytes(8, "little"))

        for fn in self._handlers:
            try:
                fn(pgn, src, dst, pri, payload)
            except Exception:
                log.exception("Handler fuer PGN %s hat geworfen", pgn)

    def _on_claim(self, src, payload):
        if src != self.address or len(payload) < 8:
            return
        other = int.from_bytes(payload[:8], "little")
        if other == self.name:
            return
        if other < self.name:
            # Der kleinere NAME gewinnt - wir muessen ausweichen.
            nxt = self._next_address()
            if nxt is None:
                log.error("keine freie Adresse mehr, Treiber bleibt stumm")
                self.address = ADDR_NULL
                self._claimed = False
                return
            log.warning("Adresse %d ist vergeben, weiche auf %d aus",
                        self.address, nxt)
            self.address = nxt
            self._claimed = False
            self._send_claim()
        else:
            # Wir gewinnen: Claim wiederholen, damit der andere weicht.
            self._send_claim()


def machine_unique(salt=0):
    """21-Bit-Eindeutigkeit aus der Maschinen-ID des GX.

    Der Salt ist wichtig, sobald mehrere eigene Treiber auf demselben GX
    am selben Bus haengen: ohne ihn baeuen sie denselben NAME, und zwei
    Knoten mit gleichem NAME koennen einen Adresskonflikt nicht mehr
    aufloesen - keiner von beiden weicht aus.
    """
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(path, "r") as f:
                return (int(f.read().strip()[:8], 16) ^ salt) & 0x1FFFFF
        except (OSError, ValueError):
            continue
    return (os.getpid() ^ salt) & 0x1FFFFF
