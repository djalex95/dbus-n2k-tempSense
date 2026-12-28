#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests der Treiberlogik. Laeuft ohne CAN-Hardware, ohne D-Bus und ohne
Venus OS: D-Bus, velib_python und GLib werden durch Attrappen ersetzt,
die Uhr durch eine gestellte.

    python3 test_driver.py

Geprueft wird das, was am Schreibtisch nicht auffaellt und auf dem Boot
weh tut: doppelte Geraete, wenn ein Sensor zwei PGNs sendet; ein
eingefrorener Messwert, wenn ein Sensor ausfaellt; ein Geraetewechsel in
VRM, wenn sich die Busadresse aendert.
"""

import struct
import sys
import types

# --------------------------------------------------------------------------
# Attrappen. Muessen VOR dem Import des Treibers stehen.
# --------------------------------------------------------------------------
class FakeClock(object):
    def __init__(self, t=1000.0):
        self.t = t

    def monotonic(self):
        return self.t

    def advance(self, dt):
        self.t += dt

    # Der Treiber benutzt aus time nur monotonic(); alles andere wird
    # durchgereicht, damit z. B. sleep in einer Attrappe nicht fehlt.
    def __getattr__(self, name):
        import time as _t
        return getattr(_t, name)


clock = FakeClock()


class FakeService(object):
    """Ersatz fuer VeDbusService."""

    instances = {}
    fail_create = set()     # Dienstnamen, deren Anlegen wirft
    fail_register = set()   # Dienstnamen, deren register() EINMAL wirft

    def __init__(self, name, bus=None, register=True):
        if name in FakeService.fail_create:
            raise RuntimeError("Anlegen abgelehnt (Testfall)")
        # Wie VeDbusService: exportiert bedingungslos den Pfad "/".
        if bus is not None:
            bus.export("/")
        self.bus = bus
        self.name = name
        self.paths = {}
        self.registered = bool(register)
        self.callbacks = {}
        self.alive = True
        FakeService.instances[name] = self

    def add_path(self, path, value, writeable=False, valuetype=None,
                 gettextcallback=None, onchangecallback=None):
        self.paths[path] = value
        if onchangecallback:
            self.callbacks[path] = onchangecallback

    def register(self):
        if self.name in FakeService.fail_register:
            FakeService.fail_register.discard(self.name)
            FakeService.instances.pop(self.name, None)
            raise RuntimeError("Name schon belegt (Testfall)")
        self.registered = True

    def unregister(self):
        self.alive = False
        FakeService.instances.pop(self.name, None)

    def __getitem__(self, path):
        return self.paths[path]

    def __setitem__(self, path, value):
        self.paths[path] = value

    def write(self, path, value):
        """Simuliert einen Schreibzugriff aus der Oberflaeche."""
        cb = self.callbacks.get(path)
        if cb is None:
            raise AssertionError("%s ist nicht schreibbar" % path)
        if cb(path, value):
            self.paths[path] = value
            return True
        return False


class FakeSettings(dict):
    """Ersatz fuer SettingsDevice. Haelt die Werte im Speicher."""

    store = {}
    drop_keys = set()       # diese Einstellungen legt localsettings NICHT an

    def __init__(self, bus, supported, callback, timeout=0):
        dict.__init__(self)
        self._cb = callback
        self._paths = {}
        for key, spec in supported.items():
            if key in FakeSettings.drop_keys:
                continue
            path = spec[0]
            self._paths[key] = path
            dict.__setitem__(self, key, FakeSettings.store.get(path, spec[1]))
            FakeSettings.store.setdefault(path, spec[1])

    def __setitem__(self, key, value):
        dict.__setitem__(self, key, value)
        FakeSettings.store[self._paths[key]] = value

    def external_change(self, key, value):
        """Simuliert eine Aenderung durch die GUI-Erweiterung."""
        old = self.get(key)
        dict.__setitem__(self, key, value)
        FakeSettings.store[self._paths[key]] = value
        self._cb(key, old, value)


class FakeBus(object):
    """Verbindung mit Objektpfaden - wie der echte D-Bus.

    Entscheidend: ein Pfad darf pro Verbindung nur EINMAL vergeben sein,
    und SystemBus() ist ein Singleton. Genau daran ist der zweite Sensor
    gescheitert.
    """

    shared = None
    created = 0

    def __init__(self, tag="privat"):
        self.tag = tag
        self.paths = set()
        self.closed = False
        FakeBus.created += 1

    def export(self, path):
        if path in self.paths:
            raise KeyError("Can't register the object-path handler for %r: "
                           "there is already a handler" % path)
        self.paths.add(path)

    def close(self):
        self.closed = True


def _shared_bus():
    if FakeBus.shared is None:
        FakeBus.shared = FakeBus("geteilt")
    return FakeBus.shared


def _install_stubs():
    dbus_mod = types.ModuleType("dbus")
    dbus_mod.SystemBus = _shared_bus
    dbus_mod.SessionBus = _shared_bus

    busmod = types.ModuleType("dbus.bus")

    class BusConnection(object):
        TYPE_SYSTEM = 0
        TYPE_SESSION = 1

        def __new__(cls, bustype=0):
            return FakeBus("privat")

    busmod.BusConnection = BusConnection
    dbus_mod.bus = busmod
    sys.modules["dbus.bus"] = busmod
    mainloop = types.ModuleType("dbus.mainloop")
    glibmod = types.ModuleType("dbus.mainloop.glib")
    glibmod.DBusGMainLoop = lambda set_as_default=False: None
    dbus_mod.mainloop = mainloop
    mainloop.glib = glibmod
    sys.modules["dbus"] = dbus_mod
    sys.modules["dbus.mainloop"] = mainloop
    sys.modules["dbus.mainloop.glib"] = glibmod

    gi = types.ModuleType("gi")
    repo = types.ModuleType("gi.repository")

    class GLibStub(object):
        PRIORITY_DEFAULT = 0
        IO_IN = 1
        timers = []

        @staticmethod
        def io_add_watch(*a, **k):
            return 1

        @staticmethod
        def timeout_add(ms, fn):
            GLibStub.timers.append(fn)
            return len(GLibStub.timers)

        @staticmethod
        def timeout_add_seconds(s, fn):
            return 1

        class MainLoop(object):
            def run(self):
                pass

    repo.GLib = GLibStub
    gi.repository = repo
    sys.modules["gi"] = gi
    sys.modules["gi.repository"] = repo

    vedbus = types.ModuleType("vedbus")
    vedbus.VeDbusService = FakeService
    sys.modules["vedbus"] = vedbus

    sd = types.ModuleType("settingsdevice")
    sd.SettingsDevice = FakeSettings
    sys.modules["settingsdevice"] = sd


_install_stubs()

import n2k_can as n2k                                   # noqa: E402
import dbus_n2k_tempsense as drv                        # noqa: E402

drv.time = clock
n2k.time = clock


# --------------------------------------------------------------------------
class FakeInterface(object):
    """N2kInterface ohne Socket. Merkt sich, was gesendet wurde."""

    def __init__(self, channel="vcan0", preferred_address=201,
                 unique_number=None, manufacturer_code=2042):
        self.channel = channel
        self.address = preferred_address
        self.name = 0x4000000000000001
        self.sent = []
        self._handlers = []
        self._claimed = True

    def add_handler(self, fn):
        self._handlers.append(fn)

    def start(self):
        pass

    def tick(self):
        pass

    def fileno(self):
        return 0

    @property
    def claimed(self):
        return self._claimed

    def send(self, pgn, payload, priority=6, dst=n2k.ADDR_GLOBAL, force=False):
        self.sent.append((pgn, bytes(payload), dst))
        return True

    def request(self, pgn, dst=n2k.ADDR_GLOBAL):
        self.sent.append((n2k.PGN_ISO_REQUEST, pgn, dst))
        return True

    # -- Testhilfen ------------------------------------------------------
    def deliver(self, pgn, src, payload, dst=n2k.ADDR_GLOBAL):
        for fn in self._handlers:
            fn(pgn, src, dst, 5, payload)


class Args(object):
    channel = "vcan0"
    address = 201
    base_instance = 60
    product_id = 0xA162
    only = None
    ignore_source = frozenset()
    with_computed = False
    key_by_address = False
    system_bus = True
    debug = False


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


def close(a, b, what, tol=0.02):
    global fails, checks
    checks += 1
    if a is None or abs(a - b) > tol:
        fails += 1
        print("  FAIL %s: %r != %r" % (what, a, b))


def section(s):
    print("\n== %s ==" % s)


def new_driver():
    """Frischer Treiber mit leerem Zustand."""
    FakeBus.shared = None
    FakeService.instances.clear()
    FakeService.fail_create.clear()
    FakeService.fail_register.clear()
    FakeSettings.store.clear()
    FakeSettings.drop_keys.clear()
    n2k.N2kInterface = FakeInterface
    drv.n2k.N2kInterface = FakeInterface
    clock.t = 1000.0
    d = drv.Driver(Args())
    d.iface = d.iface            # bereits die Attrappe
    return d


def claim(d, src, unique):
    """Address Claim eines Sensorknotens einspielen."""
    name = (unique & 0x1FFFFF) | (1234 << 21) | (170 << 40) | (75 << 49) | (4 << 60)
    d.iface.deliver(n2k.PGN_ISO_ADDRESS_CLAIM, src, name.to_bytes(8, "little"))
    return name


def temp_ext(instance, source, celsius):
    raw = int(round((celsius + n2k.KELVIN) * 1000)) & 0xFFFFFF
    return bytes([0, instance, source]) + raw.to_bytes(3, "little") + b"\xff\xff"


def temp_old(instance, source, celsius):
    raw = int(round((celsius + n2k.KELVIN) * 100)) & 0xFFFF
    return bytes([0, instance, source]) + struct.pack("<HH", raw, 0xFFFF) + b"\xff"


def settle(d, seconds=4.0, step=1.0):
    """Zeit vergehen lassen und dabei den Tick laufen lassen."""
    done = 0.0
    while done < seconds:
        clock.advance(step)
        done += step
        d._tick()


def services():
    return {n: s for n, s in FakeService.instances.items() if s.alive}


# --------------------------------------------------------------------------
section("Unbekannter Absender")

d = new_driver()
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
eq(len(d.sensors), 0, "ohne NAME kein Sensor")
check(any(p == n2k.PGN_ISO_REQUEST and v == n2k.PGN_ISO_ADDRESS_CLAIM
          for p, v, _dst in d.iface.sent), "Address Claim wurde angefragt")

# --------------------------------------------------------------------------
section("Ein Sensor entsteht")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
eq(len(d.sensors), 1, "eine Messstelle")
eq(len(services()), 0, "vor Ablauf des Fensters noch kein Dienst")

settle(d)
eq(len(services()), 1, "danach genau ein Dienst")

svc = list(services().values())[0]
check(svc.name.startswith("com.victronenergy.temperature."), "Dienstklasse")
check(svc.registered, "Dienst ist registriert")
close(svc["/Temperature"], 62.0, "Temperatur auf dem D-Bus")
eq(svc["/TemperatureType"], 3, "Maschinenraum -> Raum")
eq(svc["/Status"], drv.STATUS_OK, "Status Ok")
eq(svc["/Connected"], 1, "verbunden")
eq(svc["/DeviceInstance"], 60, "erste DeviceInstance")
eq(svc["/N2k/SourceAddress"], 30, "Quelladresse")
eq(svc["/N2k/Instance"], 0, "N2K-Instanz")
eq(svc["/N2k/Pgn"], n2k.PGN_TEMPERATURE_EXT, "speisende PGN")
check(svc["/Humidity"] is None, "Feuchte bleibt leer, solange keine kommt")
check(svc["/Pressure"] is None, "Druck bleibt leer, solange keiner kommt")

# --------------------------------------------------------------------------
section("Mehrere Quellen, gleiche Instanz")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_OUTSIDE, 18.0))
settle(d)
eq(len(services()), 2, "zwei Quellen -> zwei Dienste")
temps = sorted(s["/Temperature"] for s in services().values())
close(temps[0], 18.0, "Aussentemperatur getrennt")
close(temps[1], 62.0, "Maschinenraum getrennt")
insts = sorted(s["/DeviceInstance"] for s in services().values())
eq(insts, [60, 61], "unterschiedliche DeviceInstances")

# --------------------------------------------------------------------------
section("130312 neben 130316")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_SEA, 21.5))
d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 30,
                temp_old(0, n2k.TEMP_SOURCE_SEA, 99.0))
settle(d)
eq(len(services()), 1, "derselbe Messpunkt, ein Dienst")
close(list(services().values())[0]["/Temperature"], 21.5,
      "130316 gewinnt gegen 130312")

# Umgekehrt: erst nur 130312, dann taucht 130316 auf
d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 30,
                temp_old(0, n2k.TEMP_SOURCE_SEA, 20.0))
settle(d)
eq(len(services()), 1, "auch 130312 allein reicht fuer einen Dienst")
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_SEA, 21.5))
settle(d, 2.0)
eq(len(services()), 1, "130316 legt kein zweites Geraet an")
close(list(services().values())[0]["/Temperature"], 21.5, "und uebernimmt")

# --------------------------------------------------------------------------
section("Feuchte und Druck")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(2, n2k.TEMP_SOURCE_MAIN_CABIN, 21.0))
d.iface.deliver(n2k.PGN_HUMIDITY, 30,
                bytes([0, 2, 0]) + struct.pack("<hh",
                                               int(round(48.0 / 0.004)),
                                               0x7FFF) + b"\xff")
d.iface.deliver(n2k.PGN_ACTUAL_PRESSURE, 30,
                bytes([0, 2, 0]) + struct.pack("<i", 1013000) + b"\xff")
settle(d)
eq(len(services()), 1, "Feuchte legt kein eigenes Geraet an")
svc = list(services().values())[0]
close(svc["/Humidity"], 48.0, "Feuchte am selben Dienst")
close(svc["/Pressure"], 1013.0, "Druck am selben Dienst")

# Feuchte mit anderer Instanz gehoert nicht dazu
d.iface.deliver(n2k.PGN_HUMIDITY, 30,
                bytes([0, 7, 0]) + struct.pack("<hh",
                                               int(round(90.0 / 0.004)),
                                               0x7FFF) + b"\xff")
settle(d, 2.0)
close(svc["/Humidity"], 48.0, "fremde Instanz aendert nichts")

# Feuchte VOR der Temperatur
d = new_driver()
claim(d, 31, 0x0A0002)
d.iface.deliver(n2k.PGN_HUMIDITY, 31,
                bytes([0, 0, 0]) + struct.pack("<hh",
                                               int(round(72.0 / 0.004)),
                                               0x7FFF) + b"\xff")
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 31,
                temp_ext(0, n2k.TEMP_SOURCE_REFRIGERATOR, 4.5))
settle(d)
svc = list(services().values())[0]
close(svc["/Humidity"], 72.0, "vorher eingetroffene Feuchte wird nachgetragen")

# --------------------------------------------------------------------------
section("130311 faellt mit 130316 zusammen")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_OUTSIDE, 18.0))
d.iface.deliver(n2k.PGN_ENV_PARAMETERS, 30,
                bytes([0, n2k.TEMP_SOURCE_OUTSIDE]) +
                struct.pack("<HhH", int(round((18.0 + n2k.KELVIN) * 100)),
                            int(round(55.0 / 0.004)), 1013))
settle(d)
eq(len(services()), 1, "gleiche Instanz und Quelle -> ein Geraet")
svc = list(services().values())[0]
close(svc["/Humidity"], 55.0, "Feuchte aus 130311")
eq(svc["/Pressure"], 1013, "Druck aus 130311")

# --------------------------------------------------------------------------
section("130310 liefert zwei Messstellen")

d = new_driver()
claim(d, 32, 0x0A0003)
d.iface.deliver(n2k.PGN_ENV_PARAMETERS_OLD, 32,
                bytes([0]) + struct.pack("<HHH",
                                         int(round((14.0 + n2k.KELVIN) * 100)),
                                         int(round((17.5 + n2k.KELVIN) * 100)),
                                         1011) + b"\xff")
settle(d)
eq(len(services()), 2, "Wasser und Luft getrennt")
by_type = {s["/TemperatureType"]: s for s in services().values()}
check(2 in by_type, "Seewasser -> generisch")
check(4 in by_type, "Aussenluft -> aussen")
close(by_type[2]["/Temperature"], 14.0, "Wassertemperatur")
close(by_type[4]["/Temperature"], 17.5, "Lufttemperatur")

# --------------------------------------------------------------------------
section("Berechnete Groessen")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_DEW_POINT, 12.0))
settle(d)
eq(len(services()), 0, "Taupunkt standardmaessig aus")

args = Args()
args.with_computed = True
FakeService.instances.clear()
FakeSettings.store.clear()
clock.t = 1000.0
d = drv.Driver(args)
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_DEW_POINT, 12.0))
settle(d)
eq(len(services()), 1, "mit --with-computed doch")

# --ignore-source
args = Args()
args.ignore_source = frozenset((n2k.TEMP_SOURCE_ENGINE_ROOM,))
FakeService.instances.clear()
FakeSettings.store.clear()
clock.t = 1000.0
d = drv.Driver(args)
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_OUTSIDE, 18.0))
settle(d)
eq(len(services()), 1, "--ignore-source blendet genau eine Quelle aus")

# --only
args = Args()
args.only = {31}
FakeService.instances.clear()
FakeSettings.store.clear()
clock.t = 1000.0
d = drv.Driver(args)
claim(d, 30, 0x0A0001)
claim(d, 31, 0x0A0002)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30, temp_ext(0, 3, 62.0))
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 31, temp_ext(0, 7, 4.5))
settle(d)
eq(len(services()), 1, "--only laesst nur eine Adresse durch")

# --------------------------------------------------------------------------
section("Offset und Skalierung")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_INSIDE, 20.0))
settle(d)
svc = list(services().values())[0]

check(svc.write("/Offset", 1.5), "Offset schreibbar")
settle(d, 2.0)
close(svc["/Temperature"], 21.5, "Offset wird angewandt")

check(svc.write("/Scale", 2.0), "Scale schreibbar")
settle(d, 2.0)
close(svc["/Temperature"], 41.5, "Anzeige = Rohwert * Scale + Offset")

check(not svc.write("/Scale", 0.0), "Scale 0 wird abgewiesen")
check(not svc.write("/TemperatureType", 9), "unbekannter Typ wird abgewiesen")
check(svc.write("/TemperatureType", 6), "gueltiger Typ wird genommen")

# Und das Ganze ueberlebt einen Neustart, weil es in localsettings steht.
saved = dict(FakeSettings.store)
n2k.N2kInterface = FakeInterface
FakeService.instances.clear()
FakeSettings.store.clear()
FakeSettings.store.update(saved)
clock.t = 1000.0
d = drv.Driver(Args())
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_INSIDE, 20.0))
settle(d)
svc = list(services().values())[0]
close(svc["/Offset"], 1.5, "Offset ueberlebt den Neustart")
close(svc["/Scale"], 2.0, "Scale ueberlebt den Neustart")
eq(svc["/TemperatureType"], 6, "Typ ueberlebt den Neustart")
eq(svc["/DeviceInstance"], 60, "DeviceInstance bleibt dieselbe")

# --------------------------------------------------------------------------
section("Eigener Name")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
settle(d)
svc = list(services().values())[0]
eq(svc["/CustomName"], "Maschinenraum", "Vorgabename aus der Quelle")

check(svc.write("/CustomName", "Backbordmotor"), "Name schreibbar")
# Jetzt trifft der Installationsname des Knotens ein - der darf den
# selbst vergebenen Namen NICHT ueberschreiben.
d.iface.deliver(n2k.PGN_CONFIGURATION_INFO, 30,
                bytes([len(b"Maschinenraum vorn") + 2, 0x01]) +
                b"Maschinenraum vorn")
settle(d, 2.0)
eq(svc["/CustomName"], "Backbordmotor", "eigener Name bleibt stehen")

# --------------------------------------------------------------------------
section("Sensor faellt aus")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
settle(d)
svc = list(services().values())[0]

settle(d, drv.STALE_SECONDS + 5.0, step=5.0)
eq(svc["/Connected"], 0, "nicht mehr verbunden")
eq(svc["/Status"], drv.STATUS_UNKNOWN, "Status unbekannt")
check(svc["/Temperature"] is None, "kein eingefrorener Messwert")
eq(len(services()), 1, "Dienst bleibt vorerst stehen")

# Er kommt zurueck
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 60.0))
settle(d, 2.0)
eq(svc["/Connected"], 1, "wieder verbunden")
close(svc["/Temperature"], 60.0, "und liefert wieder")

# Bleibt er lange weg, verschwindet er ganz
settle(d, drv.REMOVE_SECONDS + 10.0, step=30.0)
eq(len(services()), 0, "nach langer Stille abgemeldet")
eq(len(d.sensors), 0, "und aus der Liste geraeumt")

# --------------------------------------------------------------------------
section("Texte mit Nullzeichen")

# So sendet es der LevelSense: Text, NUL, dann 0xFF. Ein NUL im Text macht
# auf dem GX den ganzen Dienst unlesbar ("embedded null byte").
d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 30,
                temp_old(0, n2k.TEMP_SOURCE_INSIDE, 26.0))
settle(d)
d.iface.deliver(n2k.PGN_PRODUCT_INFORMATION, 30,
                struct.pack("<HH", 2100, 1) + b"".join(
                    t.ljust(32, b"\xff") for t in (
                        b"Simple Level Monitor\x00", b"2.3.2-rc.2\x00",
                        b"1003A\x00", b"67536405\x00")) + b"\x01\x01")
name = b"Tank\x00\x00vorn"
d.iface.deliver(n2k.PGN_CONFIGURATION_INFO, 30,
                bytes([len(name) + 2, 0x01]) + name)
settle(d, 2.0)
svc = list(services().values())[0]
eq(svc["/ProductName"], "Simple Level Monitor", "Modellname ohne NUL")
eq(svc["/FirmwareVersion"], "2.3.2-rc.2", "Firmware ohne NUL")
eq(svc["/Serial"], "67536405", "Seriennummer ohne NUL")
eq(svc["/CustomName"], "Tank", "Installationsname ohne NUL")
check(not any("\x00" in v for v in svc.paths.values()
              if isinstance(v, str)), "kein Pfad enthaelt NUL")

# --------------------------------------------------------------------------
section("Sensor meldet 'nicht verfuegbar'")

# Der Knoten sendet weiter, traegt aber 0xFFFF ein. So macht es der
# Fuellstandsensor ab Firmware 2.3.2, wenn sein Messsensor ausfaellt.
OLD_NA = bytes([0xFF, 0, n2k.TEMP_SOURCE_INSIDE]) + b"\xff" * 5
EXT_NA = bytes([0xFF, 0, n2k.TEMP_SOURCE_INSIDE]) + b"\xff" * 5


def feed(d, pgn, payload, seconds, step=2.5):
    """Dieselbe Nachricht im Takt des Sensors senden."""
    done = 0.0
    while done < seconds:
        d.iface.deliver(pgn, 30, payload)
        settle(d, step, step)
        done += step


for pgn, valid, missing in (
        (n2k.PGN_TEMPERATURE_OLD, temp_old, OLD_NA),
        (n2k.PGN_TEMPERATURE_EXT, temp_ext, EXT_NA)):
    d = new_driver()
    claim(d, 30, 0x0A0001)
    feed(d, pgn, valid(0, n2k.TEMP_SOURCE_INSIDE, 26.0), 10.0)
    svc = list(services().values())[0]
    close(svc["/Temperature"], 26.0, "%d: gueltiger Wert" % pgn)
    eq(svc["/Status"], drv.STATUS_OK, "%d: Status Ok" % pgn)

    feed(d, pgn, missing, 5.0)
    check(svc["/Temperature"] is None, "%d: Wert verschwindet" % pgn)
    eq(svc["/Status"], drv.STATUS_UNKNOWN, "%d: Status unbekannt" % pgn)
    eq(svc["/Connected"], 1, "%d: Knoten bleibt verbunden" % pgn)

    # Offset aus der Oberflaeche darf keinen Wert erfinden
    svc.write("/Offset", 2.0)
    feed(d, pgn, missing, drv.STALE_SECONDS + 10.0)
    check(svc["/Temperature"] is None, "%d: bleibt leer" % pgn)
    eq(svc["/Connected"], 1, "%d: weiterhin verbunden" % pgn)
    eq(len(services()), 1, "%d: Dienst bleibt stehen" % pgn)

    # Danach ganz stumm, dann wieder da - weiter ohne Wert
    settle(d, drv.STALE_SECONDS + 5.0, step=5.0)
    eq(svc["/Connected"], 0, "%d: stumm" % pgn)
    feed(d, pgn, missing, 5.0)
    eq(svc["/Connected"], 1, "%d: wieder verbunden" % pgn)
    eq(svc["/Status"], drv.STATUS_UNKNOWN, "%d: aber ohne Wert" % pgn)

    feed(d, pgn, valid(0, n2k.TEMP_SOURCE_INSIDE, 25.0), 5.0)
    close(svc["/Temperature"], 27.0, "%d: neuer Wert mit Offset" % pgn)
    eq(svc["/Status"], drv.STATUS_OK, "%d: Status wieder Ok" % pgn)

# Von Anfang an defekt
d = new_driver()
claim(d, 30, 0x0A0001)
feed(d, n2k.PGN_TEMPERATURE_OLD, OLD_NA, 10.0)
svc = list(services().values())[0]
check(svc["/Temperature"] is None, "Start ohne Wert: leer")
eq(svc["/Status"], drv.STATUS_UNKNOWN, "Start ohne Wert: Status unbekannt")

# 130311 nur fuer die Feuchte: seine leere Temperatur loescht nichts
d = new_driver()
claim(d, 30, 0x0A0001)
env = bytes([0, n2k.TEMP_SOURCE_INSIDE]) + b"\xff\xff" + \
    struct.pack("<h", int(50 / 0.004)) + b"\xff\xff"
for _ in range(4):
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 30,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 21.0))
    d.iface.deliver(n2k.PGN_ENV_PARAMETERS, 30, env)
    settle(d, 2.0)
svc = list(services().values())[0]
close(svc["/Temperature"], 21.0, "130311 ohne Temperatur loescht nicht")
close(svc["/Humidity"], 50.0, "Feuchte kommt trotzdem an")
eq(svc["/Status"], drv.STATUS_OK, "Status Ok")

# 130316 ohne Wert, 130312 mit: der gueltige Wert zaehlt
d = new_driver()
claim(d, 30, 0x0A0001)
for _ in range(4):
    d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30, EXT_NA)
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 30,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 19.0))
    settle(d, 2.0)
svc = list(services().values())[0]
close(svc["/Temperature"], 19.0, "130312 springt ein")
eq(len(services()), 1, "ein Dienst")
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_INSIDE, 19.5))
d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 30,
                temp_old(0, n2k.TEMP_SOURCE_INSIDE, 19.0))
settle(d, 2.0)
close(svc["/Temperature"], 19.5, "danach hat 130316 wieder Vorrang")

# --------------------------------------------------------------------------
section("Knoten wechselt die Busadresse")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
settle(d)
svc = list(services().values())[0]
inst_before = svc["/DeviceInstance"]
name_before = svc.name

claim(d, 45, 0x0A0001)              # derselbe NAME, neue Adresse
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 45,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 61.0))
settle(d, 2.0)

eq(len(services()), 1, "kein zweites Geraet")
eq(list(services().values())[0].name, name_before, "derselbe Dienstname")
eq(svc["/DeviceInstance"], inst_before, "dieselbe DeviceInstance")
eq(svc["/N2k/SourceAddress"], 45, "neue Adresse wird nachgetragen")
check("45" in svc["/Mgmt/Connection"], "Verbindungstext aktualisiert")

# --------------------------------------------------------------------------
section("Ausblenden ueber localsettings")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                temp_ext(0, n2k.TEMP_SOURCE_ENGINE_ROOM, 62.0))
settle(d)
sensor = list(d.sensors.values())[0]
eq(len(services()), 1, "sichtbar")
check(sensor._settings["description"], "Beschreibung steht in localsettings")

sensor._settings.external_change("enabled", 0)
eq(len(services()), 0, "ausgeblendet -> Dienst weg")
settle(d, 5.0)
eq(len(services()), 0, "bleibt weg, auch wenn weiter Daten kommen")

sensor._settings.external_change("enabled", 1)
settle(d, 5.0)
eq(len(services()), 1, "wieder eingeschaltet -> Dienst zurueck")

# --------------------------------------------------------------------------
section("Ungueltige Rohwerte")

d = new_driver()
claim(d, 30, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_EXT, 30,
                bytes([0, 0, n2k.TEMP_SOURCE_ENGINE_ROOM]) +
                b"\xff\xff\xff\xff\xff")
settle(d)
eq(len(services()), 1, "Messstelle entsteht trotzdem")
check(list(services().values())[0]["/Temperature"] is None,
      "aber ohne erfundenen Messwert")

# --------------------------------------------------------------------------
section("Zwei Geraete mit demselben NAME")

# Genau der Fall aus dem Feld: zwei Platinen mit Firmware < 1.2.2 haben
# beide UniqueNumber 1090 und dieselbe Device Instance - und damit
# byteweise denselben NAME.
d = new_driver()
claim(d, 33, 0x0A0001)
claim(d, 34, 0x0A0001)
for _ in range(8):
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 33,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 21.0))
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 34,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 24.0))
    settle(d, 2.0)
eq(len(services()), 1, "gleicher NAME -> nur ein Geraet (so ist die Norm)")
node = list(d.nodes.values())[0]
check(node.warned_duplicate > 0, "und eine Warnung im Log")

# Ein echter Adressumzug darf NICHT als Doppelgaenger gelten.
d = new_driver()
claim(d, 30, 0x0A0001)
for _ in range(6):
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 30,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 21.0))
    settle(d, 2.0)
claim(d, 45, 0x0A0001)
for _ in range(6):
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 45,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 21.0))
    settle(d, 2.0)
eq(len(services()), 1, "Umzug: weiterhin ein Geraet")
node = list(d.nodes.values())[0]
eq(node.warned_duplicate, 0.0, "Umzug loest KEINEN Fehlalarm aus")

# --------------------------------------------------------------------------
section("--key-by-address als Notbehelf")

args = Args()
args.key_by_address = True
FakeService.instances.clear()
FakeSettings.store.clear()
clock.t = 1000.0
d = drv.Driver(args)
claim(d, 33, 0x0A0001)
claim(d, 34, 0x0A0001)
for _ in range(4):
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 33,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 21.0))
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 34,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 24.0))
    settle(d, 2.0)
eq(len(services()), 2, "trotz gleichem NAME zwei Geraete")
temps = sorted(s["/Temperature"] for s in services().values())
close(temps[0], 21.0, "Sensor an Adresse 33")
close(temps[1], 24.0, "Sensor an Adresse 34")
ids = sorted(s["/N2kSettingsId"] for s in services().values())
eq(ids, ["n2ktempadr_21_0_2", "n2ktempadr_22_0_2"],
   "Einstellungen haengen an der Adresse")
insts = sorted(s["/DeviceInstance"] for s in services().values())
eq(insts, [60, 61], "getrennte DeviceInstances")

# --------------------------------------------------------------------------
section("Ein kranker Sensor darf die anderen nicht mitreissen")

# Der Fall aus dem Feld: zwei Fuellstandsensoren, beide senden 130312,
# aber nur einer landete auf dem D-Bus.
NAME_A = 0xC0A0AA00FFDE6527      # Adresse  33, devInstance 0
NAME_B = 0xC0A0AA01FFD3673F      # Adresse 128, devInstance 1

def two_level_sensors(fail=None):
    d = new_driver()
    if fail:
        FakeService.fail_register.add(fail)
    d.iface.deliver(n2k.PGN_ISO_ADDRESS_CLAIM, 33, NAME_A.to_bytes(8, "little"))
    d.iface.deliver(n2k.PGN_ISO_ADDRESS_CLAIM, 128, NAME_B.to_bytes(8, "little"))
    for _ in range(4):
        d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 33,
                        temp_old(0, n2k.TEMP_SOURCE_INSIDE, 29.33))
        d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 128,
                        temp_old(1, n2k.TEMP_SOURCE_INSIDE, 31.40))
        settle(d, 2.0)
    return d

SVC_A = "com.victronenergy.temperature.n2k_vcan0_C0A0AA00FFDE6527_0_2"
SVC_B = "com.victronenergy.temperature.n2k_vcan0_C0A0AA01FFD3673F_1_2"

d = two_level_sensors()
eq(sorted(services()), [SVC_A, SVC_B], "im Normalfall beide Sensoren")

# Jetzt scheitert die Registrierung des ERSTEN Sensors einmal.
d = two_level_sensors(fail=SVC_A)
check(SVC_B in services(), "der zweite Sensor kommt trotzdem durch")
check(SVC_A not in services(), "der erste zunaechst nicht")
sensor_a = [s for s in d.sensors.values() if s.node.name64 == NAME_A][0]
check(sensor_a.service is None,
      "und gilt NICHT als erledigt - sonst waere er fuer immer weg")

# Nach der Wartezeit muss er von selbst nachkommen.
settle(d, 20.0, step=5.0)
d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 33,
                temp_old(0, n2k.TEMP_SOURCE_INSIDE, 29.33))
settle(d, 2.0)
eq(sorted(services()), [SVC_A, SVC_B], "zweiter Versuch holt ihn nach")
svc_a = services().get(SVC_A)
close(svc_a["/Temperature"] if svc_a else None, 29.33, "und er misst")

# Ein Sensor, der sich dauerhaft nicht anlegen laesst, darf den anderen
# nicht blockieren - auch nicht ueber viele Durchlaeufe.
d = new_driver()
FakeService.fail_create.add(SVC_A)
d.iface.deliver(n2k.PGN_ISO_ADDRESS_CLAIM, 33, NAME_A.to_bytes(8, "little"))
d.iface.deliver(n2k.PGN_ISO_ADDRESS_CLAIM, 128, NAME_B.to_bytes(8, "little"))
for _ in range(20):
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 33,
                    temp_old(0, n2k.TEMP_SOURCE_INSIDE, 29.33))
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 128,
                    temp_old(1, n2k.TEMP_SOURCE_INSIDE, 31.40))
    settle(d, 3.0)
eq(sorted(services()), [SVC_B], "der gesunde Sensor laeuft weiter")
svc_b = services().get(SVC_B)
close(svc_b["/Temperature"] if svc_b else None, 31.40, "und wird weiter versorgt")
sensor_a = [s for s in d.sensors.values() if s.node.name64 == NAME_A][0]
check(sensor_a._failures > 1, "der kranke wird weiter versucht")
check(sensor_a._retry_at > 0, "aber mit Abstand, nicht im Sekundentakt")

# --------------------------------------------------------------------------
section("localsettings legt nicht alle Pfade an")

# Ein einziger abgelehnter Pfad darf nicht den ganzen Sensor kosten.
d = new_driver()
FakeSettings.drop_keys.update({"customname", "scale"})
claim(d, 33, 0x0A0001)
d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, 33,
                temp_old(0, n2k.TEMP_SOURCE_INSIDE, 20.0))
settle(d)
eq(len(services()), 1, "Sensor entsteht trotzdem")
svc = list(services().values())[0]
close(svc["/Temperature"], 20.0, "und misst mit den Vorgabewerten")
close(svc["/Scale"], 1.0, "Skalierung faellt auf 1,0 zurueck")

# --------------------------------------------------------------------------
section("Jeder Dienst braucht seine eigene D-Bus-Verbindung")

# Der eigentliche Grund, warum von zwei Fuellstandsensoren nur einer
# auftauchte: VeDbusService exportiert den Pfad "/", SystemBus() ist ein
# Singleton, und ein Pfad ist pro Verbindung nur einmal zu haben.
d = two_level_sensors()
eq(sorted(services()), [SVC_A, SVC_B], "beide Sensoren")

buses = [s.bus for s in services().values()]
eq(len(buses), 2, "zwei Dienste")
check(buses[0] is not buses[1], "auf ZWEI verschiedenen Verbindungen")
check(all(b is not FakeBus.shared for b in buses),
      "keiner auf der geteilten Verbindung")
for b in buses:
    eq(sorted(b.paths), ["/"], "je Verbindung genau ein Wurzelobjekt")

# Und beim Abmelden muss die Verbindung mit weg, sonst sammeln sich
# Sockets an, solange Sensoren kommen und gehen.
before = FakeBus.created
sensor = [s for s in d.sensors.values() if s.node.name64 == NAME_A][0]
bus_a = sensor.service.bus
sensor.destroy()
check(bus_a.closed, "Verbindung wird beim Abmelden geschlossen")

# Drei Sensoren, drei Verbindungen - auch bei mehr als zweien.
d = new_driver()
for i, (adr, uniq, inst) in enumerate([(33, 0x0A0001, 0), (128, 0x0A0002, 1),
                                       (77, 0x0A0003, 2)]):
    claim(d, adr, uniq)
    d.iface.deliver(n2k.PGN_TEMPERATURE_OLD, adr,
                    temp_old(inst, n2k.TEMP_SOURCE_INSIDE, 20.0 + i))
settle(d)
eq(len(services()), 3, "drei Dienste")
eq(len({id(s.bus) for s in services().values()}), 3, "drei Verbindungen")

# --------------------------------------------------------------------------
print("\n%d Pruefungen, %d Fehler" % (checks, fails))
sys.exit(1 if fails else 0)
