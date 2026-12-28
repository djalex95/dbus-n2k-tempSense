#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dbus-n2k-tempSense — bringt NMEA-2000-Temperatursensoren als
com.victronenergy.temperature auf den D-Bus eines GX-Geraets.

Warum es diesen Treiber ueberhaupt gibt: Venus OS wertet am
NMEA-2000-Eingang nur wenige Geraetearten aus. Tankgeber (PGN 127505)
und GPS sind dabei, Temperatursensoren nicht - die Umwelt-PGNs 130310
bis 130316 landen im GX schlicht nirgends. Ein eigener D-Bus-Dienst ist
der offene Weg dorthin; er haengt an keiner Zulassung und an keiner
Hersteller-ID.

Ablauf:
  1. Eigene Adresse auf dem CAN-Bus beanspruchen (ISO Address Claim).
     Auch ein Mitleser braucht sie - ohne Adresse keine ISO-Requests,
     ohne Requests keine Modellnamen.
  2. Mithoeren, wer 130310 / 130311 / 130312 / 130313 / 130314 / 130316
     sendet. Jede Kombination aus Knoten, Instanz und Temperaturquelle
     wird zu einem eigenen com.victronenergy.temperature-Dienst.
  3. Modell, Firmware und Name aus 60928 / 126996 / 126998 nachziehen.
  4. Feuchte (130313) und Druck (130314) an den Temperaturdienst mit
     derselben Instanz anhaengen, statt dafuer eigene Geraete anzulegen.

Was danach ohne weiteres Zutun funktioniert, weil es Venus-Standard ist:

  * gui-v2 zeigt die Sensoren auf der Seite **Füllstände → Umgebung**
    als Messuhren und in **Einstellungen → Geräteliste**. Beides liest
    schlicht alle Dienste der Klasse "temperature" - eine
    GUI-Aenderung ist dafuer NICHT noetig.
  * gui-v1 (klassische Oberflaeche) kennt die Klasse ebenfalls, dort
    stehen sie in der Geraeteliste.
  * VRM zeichnet sie mit auf.
  * Der Relaisbetrieb nach Temperatur kann sie als Quelle waehlen.

Die GUI-Erweiterung in gui-v2/ ist deshalb Kür, nicht Pflicht: sie fügt
eine eigene Einstellungsseite hinzu, die die NMEA-2000-Herkunft zeigt
(Adresse, Instanz, Quelle, PGN) und einzelne Sensoren ausblenden kann.

Getestet gegen aufgezeichnete Busmitschnitte und den Simulator
n2k_sim.py aus diesem Verzeichnis.
"""

import argparse
import logging
import os
import sys
import time

# velib_python. Erst die mitgelieferte Kopie, dann die des Systems -
# so laeuft der Treiber auch, wenn Victron dbus-systemcalc-py umbaut.
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_HERE, "ext", "velib_python"),
           "/opt/victronenergy/dbus-systemcalc-py/ext/velib_python"):
    if os.path.isdir(_p):
        sys.path.insert(1, _p)

from dbus.mainloop.glib import DBusGMainLoop           # noqa: E402
from gi.repository import GLib                          # noqa: E402
import dbus                                             # noqa: E402

from vedbus import VeDbusService                        # noqa: E402
from settingsdevice import SettingsDevice               # noqa: E402

import n2k_can as n2k                                   # noqa: E402

log = logging.getLogger("dbus-n2k-tempSense")

VERSION = "1.3"

# Die Product ID, die Venus OS selbst fuer einen generischen
# Temperatureingang benutzt (dbus-adc). Damit loesen beide Oberflaechen
# und VRM einen sinnvollen Produktnamen auf, statt eine unbekannte Zahl
# anzuzeigen. Ueberschreibbar mit --product-id.
PRODUCT_ID = 0xA162

# /Status einer temperature: 0 Ok | 1 nicht verbunden | 2 Kurzschluss
# | 3 verpolt | 4 unbekannt. NMEA 2000 kennt keinen genaueren Grund:
# entweder kommt ein Wert, oder der Knoten meldet "nicht verfuegbar"
# (0xFFFF), oder es kommt gar nichts. Die letzten beiden sind 4.
STATUS_OK      = 0
STATUS_UNKNOWN = 4

# Bevor der Dienst auf den D-Bus geht, hoeren wir kurz zu. Nicht aus
# Bequemlichkeit: /DeviceInstance und /ProductName muessen stehen, BEVOR
# der Dienst auf dem Bus auftaucht, sonst legt VRM ein Geraet mit dem
# Platzhalternamen an und behaelt ihn. Die Antwort auf 126996 braucht
# typisch unter einer Sekunde.
REGISTER_DELAY = 3.0

# Ab hier gilt ein Sensor als stumm: /Connected 0, Werte leer. Sensoren
# senden meist alle 0,5 bis 2 s, traege Modelle alle 5 s.
STALE_SECONDS = 60.0

# Ab hier verschwindet der Dienst ganz. Bewusst gross und getrennt vom
# Wert oben: ein Sensor, der beim Ablegen kurz vom Strom faellt, soll
# nicht in VRM als neues Geraet wiederkommen. 0 = nie entfernen.
REMOVE_SECONDS = 900.0

# Wie oft die Werte auf den D-Bus geschrieben werden. Ein Sensor, der
# 10x/s sendet, muss nicht 10x/s den Bus beschaeftigen - das GUI
# aktualisiert ohnehin langsamer.
PUBLISH_INTERVAL = 1.0


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def service_bus(system=True):
    """Eine EIGENE D-Bus-Verbindung fuer genau einen Dienst.

    Der Grund ist unscheinbar und kostet einen ganzen Sensor:

      * dbus.SystemBus() und dbus.SessionBus() sind Singletons. Jeder
        Aufruf liefert dieselbe Verbindung.
      * VeDbusService exportiert in seinem Konstruktor bedingungslos ein
        Objekt auf dem Pfad "/" (vedbus.py, VeDbusRootExport).
      * Pro Verbindung darf ein Objektpfad nur einmal vergeben sein.

    Der ZWEITE Dienst auf derselben Verbindung scheitert deshalb mit
    "Can't register the object-path handler for '/': there is already a
    handler" - und zwar erst beim zweiten, weshalb ein einzelner Sensor
    tadellos laeuft und das Problem erst mit dem zweiten auffaellt.

    velib_python macht es in dbusmonitor.py genauso: eine eigene
    BusConnection statt des geteilten Singletons.

    Fuer localsettings gilt das nicht - SettingsDevice liest nur und
    exportiert nichts. Das darf auf der gemeinsamen Verbindung bleiben.
    """
    return dbus.bus.BusConnection(
        dbus.bus.BusConnection.TYPE_SYSTEM if system
        else dbus.bus.BusConnection.TYPE_SESSION)


def close_bus(bus):
    if bus is None:
        return
    try:
        bus.close()
    except Exception as e:
        log.debug("Verbindung liess sich nicht schliessen: %s", e)


def release_service(svc):
    """Einen VeDbusService vom Bus nehmen.

    velib_python hat je nach Alter unterschiedliche Wege dafuer. Wir
    probieren sie der Reihe nach - schlaegt alles fehl, bleibt der Name
    belegt, und das faellt beim naechsten Registrieren laut auf statt
    still.
    """
    if svc is None:
        return
    for meth in ("unregister", "__del__"):
        fn = getattr(svc, meth, None)
        if fn is None:
            continue
        try:
            fn()
            return
        except Exception as e:
            log.debug("%s() ging nicht: %s", meth, e)


# ==========================================================================
class NodeInfo(object):
    """Was wir ueber einen Knoten wissen, unabhaengig von seinen Sensoren."""

    def __init__(self, name64, src):
        self.name64 = name64
        self.src = src
        self.product_name = "NMEA 2000 Temperatursensor"
        self.firmware = "?"
        self.serial = "%06X" % (name64 & 0x1FFFFF)
        self.config_name = ""           # Installation Description #1
        self.info_requested = 0.0
        self.addr_seen = {}             # Quelladresse -> zuletzt gehoert
        self.warned_duplicate = 0.0
        self._last_src = src
        self._flips = []                # Zeitpunkte der Adresswechsel

    # Ab so vielen Wechseln im Fenster gilt es als zwei Geraete.
    FLIP_WINDOW = 15.0
    FLIP_LIMIT = 4

    def note_address(self, src, now):
        """Erkennt zwei Geraete, die sich denselben NAME teilen.

        Nicht ueber "mehr als eine Adresse gesehen" - das trifft auch auf
        einen ganz normalen Adressumzug zu, bei dem die letzte Meldung
        von der alten Adresse noch im Fenster liegt.

        Der Unterschied ist die Richtung: ein Umzug geht EINMAL von alt
        nach neu und bleibt dort. Zwei Geraete wechseln sich dagegen bei
        fast jeder Meldung ab. Gezaehlt werden also die Wechsel, nicht
        die Adressen.

        Der NAME IST laut ISO 11783 die Identitaet eines Knotens - teilen
        sich zwei Geraete einen, kann kein normgerechter Verbraucher sie
        auseinanderhalten. Das ist ein Busfehler, kein Sonderfall.
        """
        self.addr_seen[src] = now
        for a in [a for a, t in self.addr_seen.items()
                  if now - t > self.FLIP_WINDOW]:
            del self.addr_seen[a]

        if src != self._last_src:
            self._last_src = src
            self._flips.append(now)
        self._flips = [t for t in self._flips if now - t <= self.FLIP_WINDOW]

        if len(self._flips) >= self.FLIP_LIMIT and len(self.addr_seen) > 1:
            return sorted(self.addr_seen)
        return None

    def on_product_information(self, d):
        self.product_name = d.get("model_id") or self.product_name
        self.firmware = d.get("sw_version") or self.firmware
        self.serial = d.get("serial") or self.serial

    def on_configuration_info(self, fields):
        if fields:
            self.config_name = fields[0]


# ==========================================================================
class TempSensor(object):
    """Ein (Knoten, Instanz, Quelle) = ein com.victronenergy.temperature.

    Die Quelle gehoert bewusst in den Schluessel. Ein Geraet darf mehrere
    Temperaturen mit derselben Instanz senden - der uebliche Fall ist ein
    Kombisensor, der Aussenluft und Taupunkt meldet. Wuerde nur die
    Instanz zaehlen, wuerden sich beide Werte im selben Dienst gegenseitig
    ueberschreiben, und die Anzeige flackerte zwischen zwei Temperaturen.
    """

    def __init__(self, bus, node, instance, source, args, key_address=None):
        self.bus = bus
        self.node = node
        self.instance = instance
        self.source = source
        self.args = args

        # Nur im Notbetrieb --key-by-address gesetzt: dann ist der Sensor
        # an diese Busadresse gebunden statt an den NAME.
        self.key_address = key_address

        self.temperature = None
        self.humidity = None
        self.pressure = None
        self.last_data = time.monotonic()
        self.first_seen = time.monotonic()
        self.last_publish = 0.0
        self.dirty = True
        self.stale = False

        # Welche PGN diesen Sensor speist. 130316 hat Vorrang: gleiche
        # Messung, feinere Aufloesung, groesserer Bereich. Wer beides
        # sendet, soll nicht doppelt gezaehlt werden.
        self.pgn = None

        self.service = None
        self._svc_bus = None            # eigene Verbindung, siehe service_bus
        self._settings = None
        self._skeys = {}
        self.device_instance = None
        self._retry_at = 0.0            # naechster Registrierungsversuch
        self._failures = 0

        self.offset = 0.0
        self.scale = 1.0
        self.temperature_type = n2k.source_to_victron_type(source)
        self.custom_name = ""
        self.enabled = True

    # -- Identitaet ------------------------------------------------------
    @property
    def key(self):
        if self.key_address is not None:
            return ("adr", self.key_address, self.instance, self.source)
        return (self.node.name64, self.instance, self.source)

    @property
    def settings_id(self):
        """Stabil ueber Neustarts UND ueber Adresswechsel hinweg.

        Der 64-Bit-NAME ist dafuer gemacht, die Quelladresse waere es
        nicht: die kann sich bei jedem Adresskonflikt aendern, und dann
        stuende in VRM ploetzlich ein zweites Geraet.

        Mit --key-by-address gilt genau dieser Vorbehalt - siehe README.
        """
        if self.key_address is not None:
            return "n2ktempadr_%02X_%d_%d" % (self.key_address, self.instance,
                                              self.source)
        return "n2ktemp_%016X_%d_%d" % (self.node.name64, self.instance,
                                        self.source)

    @property
    def default_name(self):
        base = n2k.source_name(self.source)
        return base if self.instance == 0 else "%s %d" % (base, self.instance)

    def describe(self):
        return "%s · Instanz %d · %s" % (self.default_name, self.instance,
                                         self.node.product_name)

    # -- Einstellungen ---------------------------------------------------
    def load_settings(self, wanted_instance):
        """DeviceInstance und Benutzereinstellungen bei localsettings anmelden.

        Alles, was der Benutzer im GUI verstellt - Name, Typ, Offset,
        Skalierung -, gehoert dorthin und nicht in eine eigene Datei. Nur
        so ueberlebt es einen Neustart und steckt in einem Backup des GX.
        """
        base = "/Settings/Devices/%s/" % self.settings_id
        supported = {
            "instance": [base + "ClassAndVrmInstance",
                         "temperature:%d" % wanted_instance, "", ""],
            "customname": [base + "CustomName", "", "", ""],
            "type": [base + "TemperatureType", self.temperature_type, 0, 6],
            "offset": [base + "Offset", 0.0, -100.0, 100.0],
            "scale": [base + "Scale", 1.0, 0.0, 10.0],
            "enabled": [base + "Enabled", 1, 0, 1],
            # Reine Beschriftung fuer die Einstellungsseite. Sie steht in
            # localsettings, damit die Seite auch AUSGEBLENDETE Sensoren
            # noch benennen kann - deren D-Bus-Dienst gibt es dann ja
            # nicht mehr, aus dem waere nichts mehr zu lesen.
            "description": [base + "Description", "", "", ""],
        }
        try:
            self._settings = SettingsDevice(self.bus, supported,
                                            self._on_setting_changed, timeout=10)
        except Exception:
            log.exception("localsettings nicht erreichbar - Einstellungen "
                          "fuer %s ueberleben keinen Neustart", self.settings_id)
            self._settings = None
            self.device_instance = wanted_instance
            return

        # Jede Einstellung einzeln und abgesichert lesen. localsettings
        # beantwortet AddSettings pro Pfad mit einem eigenen Fehlercode,
        # und SettingsDevice legt nur die erfolgreichen an - ein einziger
        # abgelehnter Pfad liess hier vorher einen KeyError hochgehen und
        # den ganzen Sensor verschwinden.
        def read(key, conv, default):
            try:
                return conv(self._settings[key])
            except Exception:
                log.warning("Einstellung %r fuer %s nicht lesbar, nehme %r",
                            key, self.settings_id, default)
                return default

        self.device_instance = read(
            "instance", lambda v: int(str(v).split(":")[-1]), wanted_instance)
        self.custom_name = read("customname", lambda v: str(v or ""), "")
        self.temperature_type = read("type", int, self.temperature_type)
        self.offset = read("offset", float, 0.0)
        self.scale = read("scale", float, 1.0)
        self.enabled = read("enabled", lambda v: bool(int(v)), True)
        self._store("description", self.describe())

    def _store(self, key, value):
        if self._settings is None:
            return
        try:
            self._settings[key] = value
        except Exception:
            log.exception("konnte %s nicht speichern", key)

    def _on_setting_changed(self, setting, old, new):
        """Ruft localsettings, wenn jemand ANDERS die Einstellung aendert.

        Genau das macht die GUI-Erweiterung: sie schreibt in
        localsettings, nicht auf den Dienst. Nur so laesst sich ein
        ausgeblendeter Sensor wieder einschalten - sein Dienst ist ja weg.
        """
        if setting == "enabled":
            want = bool(int(new))
            if want != self.enabled:
                self.enabled = want
                log.info("%s wurde im GUI %s", self.settings_id,
                         "eingeschaltet" if want else "ausgeblendet")
                if want:
                    self.dirty = True
                else:
                    self.destroy(keep_settings=True)
        elif setting == "customname" and self.service is not None:
            self.custom_name = new or ""
            self.service["/CustomName"] = self.custom_name

    # -- D-Bus -----------------------------------------------------------
    def create_service(self):
        svc_name = "com.victronenergy.temperature.n2k_%s_%s" % (
            self.args.channel, self.settings_id.split("_", 1)[1])

        # Eigene Verbindung je Dienst - siehe service_bus(). Auf der
        # gemeinsamen scheitert jeder Dienst ausser dem ersten.
        bus = service_bus(self.args.system_bus)

        # register=False: /DeviceInstance muss stehen, bevor der Dienst
        # auf dem Bus auftaucht - sonst sieht Venus ein halbes Geraet.
        try:
            s = VeDbusService(svc_name, bus=bus, register=False)
        except Exception:
            close_bus(bus)
            raise

        s.add_path("/Mgmt/ProcessName", "dbus-n2k-tempSense")
        s.add_path("/Mgmt/ProcessVersion", VERSION)
        s.add_path("/Mgmt/Connection", self._connection_text())
        s.add_path("/DeviceInstance", self.device_instance)
        s.add_path("/ProductId", self.args.product_id)
        s.add_path("/ProductName", self.node.product_name)
        s.add_path("/FirmwareVersion", self.node.firmware)
        s.add_path("/HardwareVersion", 0)
        s.add_path("/Serial", self.node.serial)
        s.add_path("/Connected", 1)

        name = self.custom_name or self.node.config_name or self.default_name
        s.add_path("/CustomName", name, writeable=True,
                   onchangecallback=self._on_custom_name)

        s.add_path("/Temperature", None, writeable=False,
                   gettextcallback=lambda _p, v: "%.1f °C" % v)
        s.add_path("/TemperatureType", self.temperature_type, writeable=True,
                   valuetype=int, onchangecallback=self._on_type)
        s.add_path("/Status", STATUS_OK)

        # Offset und Skalierung sind Venus-Standard fuer diese Klasse -
        # die Einstellungsseite der Oberflaeche bietet sie von selbst an,
        # sobald die Pfade da sind. Rechnung: Anzeige = Rohwert * Scale
        # + Offset, genau wie bei dbus-adc.
        s.add_path("/Offset", self.offset, writeable=True,
                   onchangecallback=self._on_offset)
        s.add_path("/Scale", self.scale, writeable=True,
                   onchangecallback=self._on_scale)

        # Immer anlegen, auch wenn der Sensor sie nie sendet. Ein Pfad
        # ohne Wert ist fuer die Oberflaeche ungueltig und wird
        # ausgeblendet - ein Pfad, den es gar nicht gibt, muesste den
        # Dienst neu registrieren, sobald doch ein Wert kaeme.
        s.add_path("/Humidity", None,
                   gettextcallback=lambda _p, v: "%.0f %%" % v)
        s.add_path("/Pressure", None,
                   gettextcallback=lambda _p, v: "%.0f hPa" % v)

        # Herkunft. Kein Venus-Standard, stoert aber niemanden und ist
        # genau das, was die Einstellungsseite der GUI-Erweiterung zeigt.
        # Der Schluessel, unter dem die Einstellungen dieses Sensors in
        # localsettings liegen. Damit findet die Einstellungsseite der
        # GUI-Erweiterung den Eintrag, ohne den Dienstnamen zerlegen zu
        # muessen - und ohne dass eine Umbenennung sie zerreisst.
        #
        # Bewusst auf oberster Ebene und nicht unter /N2k/: die
        # Filterfunktion von FilteredDeviceModel in gui-v2 kommt nur an
        # DIREKTE Kinder heran ("ChildValue", nicht "Some/Deeper/Value").
        # Ueber diesen Pfad trennt die Erweiterung unsere Sensoren von
        # Ruuvi-Sensoren und den Klemmen am Cerbo.
        s.add_path("/N2kSettingsId", self.settings_id)

        s.add_path("/N2k/SourceAddress", self.node.src)
        s.add_path("/N2k/Name", "%016X" % self.node.name64)
        s.add_path("/N2k/Instance", self.instance)
        s.add_path("/N2k/Source", self.source)
        s.add_path("/N2k/SourceName", n2k.source_name(self.source))
        s.add_path("/N2k/Pgn", self.pgn or 0)
        s.add_path("/N2k/Channel", self.args.channel)

        # Erst registrieren, DANN merken.
        #
        # Andersherum - und so stand es hier - verschluckt ein
        # fehlgeschlagenes register() den Sensor dauerhaft: self.service
        # ist gesetzt, also haelt ensure_service ihn fuer erledigt und
        # versucht es nie wieder, aber auf dem Bus ist er nie
        # aufgetaucht. Kein Fehler im GUI, kein zweiter Versuch, nur ein
        # Sensor, der fehlt.
        try:
            s.register()
        except Exception:
            release_service(s)
            close_bus(bus)
            raise
        self.service = s
        self._svc_bus = bus
        log.info("Dienst %s angelegt, DeviceInstance %d (%s)",
                 svc_name, self.device_instance, self.describe())

    def _connection_text(self):
        return "NMEA 2000 (%s), Adresse %d, Instanz %d" % (
            self.args.channel, self.node.src, self.instance)

    def ensure_service(self, next_instance_fn):
        """Dienst anlegen, sobald das Zuhoerfenster abgelaufen ist.

        Scheitert das, wird es spaeter erneut versucht - mit wachsendem
        Abstand, damit ein dauerhaft unmoegliches Geraet nicht im
        Sekundentakt ins Log schreibt.
        """
        now = time.monotonic()
        if self.service is not None or not self.enabled:
            return False
        if now - self.first_seen < REGISTER_DELAY:
            return False
        if now < self._retry_at:
            return False

        try:
            if self.device_instance is None:
                self.load_settings(next_instance_fn())
            if not self.enabled:        # kann aus localsettings kommen
                log.info("%s ist ausgeblendet, kein Dienst", self.settings_id)
                return False
            self.create_service()
        except Exception:
            self._failures += 1
            delay = min(300.0, 15.0 * self._failures)
            self._retry_at = now + delay
            log.exception("Dienst fuer %s liess sich nicht anlegen "
                          "(Versuch %d), neuer Versuch in %.0f s",
                          self.settings_id, self._failures, delay)
            return False

        self._failures = 0
        return True

    # -- Messwerte -------------------------------------------------------
    def update(self, d):
        """Eine dekodierte Messung einarbeiten."""
        self.last_data = time.monotonic()

        if "temperature" in d and d["temperature"] is None:
            # "Nicht verfuegbar": der Knoten lebt, sein Fuehler nicht. Der
            # letzte Wert muss weg, sonst bliebe er fuer immer stehen -
            # das Telegramm haelt den Sensor ja aktuell. Nur die PGN, die
            # den Wert liefert, darf ihn loeschen: manche Knoten senden
            # daneben 130311 und lassen dort die Temperatur leer.
            if d["pgn"] == self.pgn and self.temperature is not None:
                self.temperature = None
                self.dirty = True
                log.info("%s: Sensor meldet keinen gueltigen Wert",
                         self.settings_id)
        elif "temperature" in d:
            if self.temperature is None and self.service is not None:
                log.info("%s: gueltiger Wert", self.settings_id)
            self.temperature = d["temperature"]
            if d["pgn"] != self.pgn:
                self.pgn = d["pgn"]
                if self.service is not None:
                    self.service["/N2k/Pgn"] = self.pgn
            self.dirty = True
        if d.get("humidity") is not None:
            self.humidity = d["humidity"]
            self.dirty = True
        if d.get("pressure") is not None:
            self.pressure = d["pressure"]
            self.dirty = True

    def publish(self, now):
        if self.service is None:
            return
        if not self.dirty and not self._stale_changed(now):
            return
        if now - self.last_publish < PUBLISH_INTERVAL:
            return
        self.last_publish = now
        self.dirty = False

        stale = (now - self.last_data) > STALE_SECONDS
        if stale != self.stale:
            self.stale = stale
            self.service["/Connected"] = 0 if stale else 1
            log.info("%s: %s", self.settings_id,
                     "keine Daten mehr" if stale else "wieder da")

        self.service["/Status"] = (
            STATUS_UNKNOWN if stale or self.temperature is None else STATUS_OK)

        if stale:
            # Leer statt eingefroren. Ein Wert von gestern, der aussieht
            # wie einer von jetzt, ist schlimmer als gar keiner.
            self.service["/Temperature"] = None
            self.service["/Humidity"] = None
            self.service["/Pressure"] = None
            return

        self.service["/Temperature"] = (
            None if self.temperature is None else
            round(self.temperature * self.scale + self.offset, 2))
        self.service["/Humidity"] = self.humidity
        self.service["/Pressure"] = self.pressure

    def _stale_changed(self, now):
        return ((now - self.last_data) > STALE_SECONDS) != self.stale

    def gone(self, now):
        if REMOVE_SECONDS <= 0:
            return False
        return (now - self.last_data) > REMOVE_SECONDS

    def set_address(self, src):
        # Im Notbetrieb ist der Sensor an seine Adresse gebunden - dann
        # gibt es hier nichts nachzutragen.
        if self.key_address is not None:
            return
        if self.service is not None:
            self.service["/Mgmt/Connection"] = self._connection_text()
            self.service["/N2k/SourceAddress"] = src

    def refresh_node_info(self):
        if self.service is None:
            return
        self.service["/ProductName"] = self.node.product_name
        self.service["/FirmwareVersion"] = self.node.firmware
        self.service["/Serial"] = self.node.serial
        self._store("description", self.describe())
        # Den Namen aus dem Knoten nur uebernehmen, solange der Benutzer
        # keinen eigenen gesetzt hat - was er eintippt, gehoert ihm.
        if not self.custom_name and self.node.config_name:
            self.service["/CustomName"] = self.node.config_name

    # -- vom GUI ---------------------------------------------------------
    def _on_custom_name(self, path, value):
        self.custom_name = str(value)
        self._store("customname", self.custom_name)
        return True

    def _on_type(self, path, value):
        try:
            t = int(value)
        except (TypeError, ValueError):
            return False
        if not 0 <= t <= 6:
            return False
        self.temperature_type = t
        self._store("type", t)
        return True

    def _on_offset(self, path, value):
        try:
            self.offset = clamp(float(value), -100.0, 100.0)
        except (TypeError, ValueError):
            return False
        self._store("offset", self.offset)
        self.dirty = True
        self.last_publish = 0.0
        return True

    def _on_scale(self, path, value):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return False
        if v <= 0:                      # eine Skalierung von 0 loescht die Messung
            return False
        self.scale = clamp(v, 0.1, 10.0)
        self._store("scale", self.scale)
        self.dirty = True
        self.last_publish = 0.0
        return True

    # -- Abbau -----------------------------------------------------------
    def destroy(self, keep_settings=False):
        """Dienst vom D-Bus nehmen."""
        if self.service is None:
            return
        release_service(self.service)
        self.service = None
        # Die eigene Verbindung mit schliessen, sonst sammeln sich bei
        # jedem Kommen und Gehen eines Sensors Sockets an.
        close_bus(self._svc_bus)
        self._svc_bus = None
        log.info("%s abgemeldet", self.settings_id)


# ==========================================================================
class Driver(object):
    def __init__(self, args):
        self.args = args
        self.bus = dbus.SystemBus() if args.system_bus else dbus.SessionBus()
        self.nodes = {}                 # NAME -> NodeInfo
        self.addr2name = {}             # Quelladresse -> NAME
        self.sensors = {}               # (NAME, Instanz, Quelle) -> TempSensor
        self.aux = {}                   # (NAME, Instanz) -> Feuchte/Druck
        self._next_instance = args.base_instance

        # Der Salt trennt uns vom Dimmertreiber: liefe der auf demselben
        # GX am selben Bus, haetten beide sonst denselben NAME und
        # koennten einen Adresskonflikt nicht mehr aufloesen.
        self.iface = n2k.N2kInterface(
            channel=args.channel,
            preferred_address=args.address,
            unique_number=n2k.machine_unique(salt=0x1A5))
        self.iface.add_handler(self.on_message)
        self.iface.start()

        GLib.io_add_watch(self.iface.fileno(), GLib.PRIORITY_DEFAULT,
                          GLib.IO_IN, self._on_can_readable)
        GLib.timeout_add(250, self._tick)
        GLib.timeout_add_seconds(30, self._scan)

    # -- Ereignisse ------------------------------------------------------
    def _on_can_readable(self, fd, condition):
        try:
            self.iface.read_ready()
        except Exception:
            log.exception("Fehler beim CAN-Lesen")
        return True

    def _take_instance(self):
        """Naechste freie DeviceInstance als Wunsch an localsettings.

        Nur ein Wunsch: vergibt localsettings die Nummer schon anders,
        bekommen wir eine andere zurueck. Hochzaehlen verhindert
        trotzdem, dass beim allerersten Start alle Sensoren dieselbe
        Nummer anfragen und sich gegenseitig verschieben.
        """
        i = self._next_instance
        self._next_instance += 1
        return i

    def _tick(self):
        try:
            self.iface.tick()
        except Exception:
            log.exception("Fehler in der CAN-Schicht")

        now = time.monotonic()

        # Jeder Sensor in seinem eigenen try.
        #
        # Vorher lag die Schleife INNERHALB eines einzigen try: warf ein
        # Sensor, brach der Durchlauf ab und alle dahinter wurden in
        # diesem Tick uebersprungen. Bei einem dauerhaften Fehler kam
        # damit nie wieder einer von ihnen an die Reihe - ein einziger
        # kranker Sensor legte alle anderen still.
        for sensor in list(self.sensors.values()):
            try:
                sensor.ensure_service(self._take_instance)
                sensor.publish(now)
                if sensor.gone(now):
                    sensor.destroy()
                    self.sensors.pop(sensor.key, None)
                    log.info("%s seit %.0f s stumm, entfernt",
                             sensor.settings_id, REMOVE_SECONDS)
            except Exception:
                log.exception("Fehler bei %s", sensor.settings_id)
        return True

    def _scan(self):
        """Wer ist da? Ein globaler Request auf 60928 holt alle Knoten aus
        der Reserve, auch die, die gerade nichts zu melden haben."""
        if self.iface.claimed:
            self.iface.request(n2k.PGN_ISO_ADDRESS_CLAIM)
        return True

    # -- Busverkehr ------------------------------------------------------
    def on_message(self, pgn, src, dst, priority, payload):
        if src == self.iface.address:
            return

        if pgn == n2k.PGN_ISO_ADDRESS_CLAIM:
            d = n2k.decode_address_claim(payload)
            if d:
                self._on_address_claim(src, d["name"])
            return

        name64 = self.addr2name.get(src)

        if pgn in n2k.TEMPERATURE_PGNS:
            if name64 is None:
                # Wir kennen den Absender noch nicht - erst den NAME
                # holen, der ist unser stabiler Schluessel. Bis die
                # Antwort da ist, geht diese Messung verloren; bei einem
                # Sensor, der im Sekundentakt sendet, faellt das nicht auf.
                self.iface.request(n2k.PGN_ISO_ADDRESS_CLAIM, dst=src)
                return
            self._on_measurements(name64, src, pgn, payload)
            return

        if name64 is None or name64 not in self.nodes:
            return
        node = self.nodes[name64]

        if pgn == n2k.PGN_PRODUCT_INFORMATION:
            d = n2k.decode_product_information(payload)
            if d:
                node.on_product_information(d)
                self._refresh_node(node)
        elif pgn == n2k.PGN_CONFIGURATION_INFO:
            node.on_configuration_info(n2k.decode_configuration_info(payload))
            self._refresh_node(node)

    def _on_address_claim(self, src, name64):
        old = self.addr2name.get(src)
        self.addr2name[src] = name64
        if old is not None and old != name64:
            log.debug("Adresse %d gehoert jetzt %016X (vorher %016X)",
                      src, name64, old)
        node = self.nodes.get(name64)
        if node is not None and node.src != src:
            # Kein Umzug, sondern zwei Geraete? Das entscheidet
            # note_address anhand der zuletzt gehoerten Adressen.
            if not node.addr_seen or list(node.addr_seen) == [src]:
                log.info("Knoten %016X ist von Adresse %d nach %d gewandert",
                         name64, node.src, src)
            node.src = src
            for sensor in self.sensors.values():
                if sensor.node is node:
                    sensor.set_address(src)

    def _refresh_node(self, node):
        for sensor in self.sensors.values():
            if sensor.node is node:
                sensor.refresh_node_info()

    def _ensure_node(self, name64, src):
        node = self.nodes.get(name64)
        if node is None:
            node = NodeInfo(name64, src)
            self.nodes[name64] = node
            log.info("Knoten %016X auf Adresse %d gefunden", name64, src)
        node.src = src

        now = time.monotonic()

        # Zwei Geraete mit demselben NAME? Das ist ein Busfehler, und er
        # sieht von aussen nach gar nichts aus: die beiden streiten sich
        # nicht einmal um die Adresse, solange sie auf verschiedenen
        # sitzen. Auffallen tut es erst daran, dass ein Verbraucher, der
        # sich normgerecht am NAME orientiert, nur EIN Geraet sieht.
        duplicate = node.note_address(src, now)
        if duplicate and now - node.warned_duplicate > 300.0:
            node.warned_duplicate = now
            log.warning(
                "Zwei Geraete senden mit demselben NMEA-2000-NAME %016X, "
                "von den Adressen %s. Laut ISO 11783 ist der NAME die "
                "Identitaet eines Knotens - der Treiber kann sie damit "
                "nicht auseinanderhalten und legt nur EIN Geraet an. "
                "Abhilfe: unterschiedliche Unique Number oder Device "
                "Instance in den Sensoren. Notbehelf: --key-by-address.",
                node.name64, ", ".join(str(a) for a in duplicate))

        # Modellname und Installationsname nachfragen, aber nicht in
        # jedem Zyklus - ein Sensor, der nie antwortet, soll den Bus
        # nicht mit Requests zumuellen.
        if now - node.info_requested > 60.0:
            node.info_requested = now
            self.iface.request(n2k.PGN_PRODUCT_INFORMATION, dst=src)
            self.iface.request(n2k.PGN_CONFIGURATION_INFO, dst=src)
        return node

    def _on_measurements(self, name64, src, pgn, payload):
        results = n2k.decode_temperature_message(pgn, payload)
        if not results:
            return
        if self.args.only and src not in self.args.only:
            return

        node = self._ensure_node(name64, src)

        for d in results:
            if pgn in (n2k.PGN_HUMIDITY, n2k.PGN_ACTUAL_PRESSURE):
                self._on_aux(node, d)
                continue

            source = d["source"]
            if source in self.args.ignore_source:
                continue
            if source in n2k.COMPUTED_SOURCES and not self.args.with_computed:
                continue

            key_address = src if self.args.key_by_address else None
            key = (("adr", src, d["instance"], source) if key_address is not None
                   else (name64, d["instance"], source))
            sensor = self.sensors.get(key)
            if sensor is None:
                sensor = TempSensor(self.bus, node, d["instance"], source,
                                    self.args, key_address=key_address)
                sensor.pgn = pgn
                self.sensors[key] = sensor
                log.info("neue Messstelle: %s (PGN %d)", sensor.describe(), pgn)
            elif sensor.pgn == n2k.PGN_TEMPERATURE_EXT and \
                    pgn == n2k.PGN_TEMPERATURE_OLD and \
                    sensor.temperature is not None:
                # Der Knoten sendet dieselbe Messung in beiden Formaten.
                # 130316 hat Vorrang - feiner aufgeloest und ohne die
                # Bereichsgrenze bei rund 382 °C. Nur wenn sie keinen
                # gueltigen Wert traegt, darf 130312 einspringen.
                continue

            sensor.update(d)

            # Feuchte und Druck, die vor der Temperatur eintrafen,
            # nachtragen.
            pending = self.aux.get((name64, d["instance"]))
            if pending:
                sensor.update(dict(pending, pgn=pgn))

    def _on_aux(self, node, d):
        """Feuchte (130313) oder Druck (130314) einsortieren.

        Beide PGNs haben ein Quellenfeld, das eine EIGENE Aufzaehlung ist
        - 'Innen' heisst dort etwas anderes als in der Temperature
        Source. Ueber die Quelle zuzuordnen waere also geraten. Ueber die
        Instanz ist es das nicht: die Norm meint damit denselben
        physischen Messpunkt.
        """
        aux_key = (node.name64, d["instance"])
        stored = self.aux.setdefault(aux_key, {})
        if d.get("humidity") is not None:
            stored["humidity"] = d["humidity"]
        if d.get("pressure") is not None:
            stored["pressure"] = d["pressure"]

        targets = [s for s in self.sensors.values()
                   if s.node is node and s.instance == d["instance"]]
        for sensor in targets:
            sensor.update(dict(stored, pgn=d["pgn"]))


# ==========================================================================
def main():
    p = argparse.ArgumentParser(
        description="NMEA-2000-Temperatursensoren auf den Venus-D-Bus bringen.")
    p.add_argument("--channel", default="can0",
                   help="SocketCAN-Schnittstelle (default: can0)")
    p.add_argument("--address", type=int, default=201,
                   help="Wunschadresse des Treibers auf dem Bus (default: 201; "
                        "dbus-n2k-dimmer benutzt 200)")
    p.add_argument("--base-instance", type=int, default=60,
                   help="Start-DeviceInstance, wenn localsettings noch keine "
                        "vergeben hat (default: 60)")
    p.add_argument("--product-id", type=lambda s: int(s, 0), default=PRODUCT_ID,
                   help="ProductId der Dienste (default: 0x%X)" % PRODUCT_ID)
    p.add_argument("--only", type=int, action="append",
                   help="nur diese Quelladressen auswerten, mehrfach angebbar")
    p.add_argument("--ignore-source", type=int, action="append", default=[],
                   help="Temperature Source ignorieren (0..15), mehrfach "
                        "angebbar. Siehe README fuer die Nummern.")
    p.add_argument("--key-by-address", action="store_true",
                   help="Sensoren an der Busadresse festmachen statt am "
                        "64-Bit-NAME. NOTBEHELF fuer Geraete, die sich einen "
                        "NAME teilen. Nachteil: zieht ein Knoten auf eine "
                        "andere Adresse um, entsteht in VRM ein neues Geraet.")
    p.add_argument("--with-computed", action="store_true",
                   help="auch berechnete Groessen als Sensor anlegen "
                        "(Taupunkt, Windchill, Hitzeindex)")
    p.add_argument("--session-bus", dest="system_bus", action="store_false",
                   help="zum Testen auf dem Session-Bus laufen")
    p.add_argument("-d", "--debug", action="store_true")
    p.set_defaults(system_bus=True)
    args = p.parse_args()
    args.ignore_source = set(args.ignore_source or [])
    args.only = set(args.only) if args.only else None

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s")

    DBusGMainLoop(set_as_default=True)
    Driver(args)
    log.info("dbus-n2k-tempSense %s laeuft auf %s", VERSION, args.channel)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
