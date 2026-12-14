# Installation auf dem Cerbo

Die IP unten ist deine (`192.168.178.51`), die Schnittstelle `can8`. Der
Ablauf ist derselbe wie bei `dbus-n2k-dimmer` — beide Treiber laufen
nebeneinander, es muss nichts entfernt werden.

---

## 1. Hochladen

Auf deinem PC:

```powershell
cd C:\Users\a_hae\Documents\Firmware
scp -r dbus-n2k-tempSense root@192.168.178.51:/data/
```

## 2. Schnittstelle eintragen

`config` wird von `install.sh` **nicht** überschrieben — sie überlebt jedes
Update des Treibers. Voreingestellt ist bereits `CHANNEL=can8` und
`ADDRESS=201`. Prüfen:

```sh
ssh root@192.168.178.51
ip -br link | grep can
```

## 3. Installieren

```sh
sh /data/dbus-n2k-tempSense/install.sh
```

Das Skript

* bereinigt CRLF, falls von Windows kopiert,
* prüft `dbus`, `gi.repository` und `velib_python`,
* lässt den Selbsttest der PGN-Dekoder laufen,
* prüft, ob `CHANNEL` existiert und UP ist,
* **warnt, wenn `dbus-n2k-dimmer` sich dieselbe Busadresse wünscht**,
* legt beide Symlinks an (`/opt/victronenergy/service` für dauerhaft,
  `/service` für sofort) und den Eintrag in `/data/rc.local`, damit der
  Dienst ein Firmware-Update übersteht.

## 4. Nachsehen

```sh
svstat /service/dbus-n2k-tempSense
tail -F /var/log/dbus-n2k-tempSense/current
```

Im Log sollte innerhalb weniger Sekunden stehen:

```
Adresse 201 beansprucht (NAME 0x...)
Knoten 4096AA009A4A0001 auf Adresse 30 gefunden
neue Messstelle: Maschinenraum · Instanz 0 · SIM EnvSensor 3000 (PGN 130316)
Dienst com.victronenergy.temperature.n2k_can8_... angelegt, DeviceInstance 60
```

Und auf dem D-Bus:

```sh
dbus -y | grep temperature
```

## 5. Im GUI

Ohne jede weitere Änderung:

* **Füllstände → Umgebung** — je Sensor eine Messuhr, mit Feuchte, falls
  vorhanden
* **Einstellungen → Geräteliste** — Details, Typ, Offset, Skalierung

Die optionale Einstellungsseite mit der NMEA-2000-Herkunft und dem Schalter
zum Ausblenden muss in gui-v2 einkompiliert werden, siehe
[`gui-v2/README.md`](gui-v2/README.md).

---

## Ohne Sensoren ausprobieren

Auf dem Cerbo geht das mit einem virtuellen Bus, ohne den echten VE.Can-Port
anzufassen:

```sh
modprobe vcan
ip link add dev vcan0 type vcan
ip link set up vcan0

svc -d /service/dbus-n2k-tempSense
python3 /data/dbus-n2k-tempSense/n2k_sim.py --channel vcan0 &
python3 /data/dbus-n2k-tempSense/dbus_n2k_tempsense.py --channel vcan0 -d
```

Danach `Strg-C`, den Simulator mit `kill %1` beenden und den Dienst mit
`svc -u /service/dbus-n2k-tempSense` wieder hochfahren.

> Den Simulator niemals auf `can8` legen. Dort hängen echte Geräte, die auf
> einen fremden Address Claim reagieren.

---

## Deinstallieren

```sh
sh /data/dbus-n2k-tempSense/uninstall.sh
rm -rf /data/dbus-n2k-tempSense
```

Das Skript hält den Dienst an, entfernt beide Symlinks, den Eintrag aus
`/data/rc.local`, die Logdateien **und die Einträge in localsettings**.

Der letzte Punkt ist der, den man leicht übersieht: DeviceInstance, Namen, Typ,
Offset und die Ausblendungen liegen unter `/Settings/Devices/n2ktemp_…` und
überleben sonst jede Neuinstallation. Eine liegengebliebene DeviceInstance
sorgt dafür, dass derselbe Sensor in VRM als zweites Gerät auftaucht.

Kontrolle:

```sh
dbus -y | grep -i n2ktemp     # muss leer bleiben
ls /opt/victronenergy/service/ | grep n2k
```
