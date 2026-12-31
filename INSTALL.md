# Installation auf einem GX-Gerät

`dbus-n2k-tempSense` ist ein Paket im SetupHelper-Format, `setup` installiert
aber auch ohne SetupHelper. Es läuft neben `dbus-n2k-dimmer`, dort muss nichts
geändert werden.

## 1. Installieren

**Mit venuspkg (empfohlen):** im Windows-Programm venuspkg
(github.com/djalex95/venuspkg) den GX verbinden, `dbus-n2k-tempSense`
auswählen, „Install / update from GitHub...“. Kommandozeile:

```powershell
python venuspkg.py deploy dbus-n2k-tempSense
```

**Mit PackageManager** (nur mit SetupHelper und klassischer Oberfläche):
Paketname `dbus-n2k-tempSense`, GitHub-User `djalex95`, Branch/Tag `latest`.

**Von Hand:** Archiv eines Tags von GitHub nach `/data/dbus-n2k-tempSense`
entpacken, dann `/data/dbus-n2k-tempSense/setup install`.

## 2. Einstellungen

`setup` legt beim ersten Install `/data/setupOptions/dbus-n2k-tempSense/config`
aus `config.default` an (oder übernimmt die `config` einer Altinstallation).
Ein Update überschreibt sie nicht. Voreingestellt sind `CHANNEL=can8` und
`ADDRESS=201`. In venuspkg: „Edit config...“.

```sh
ip -br link | grep can
vi /data/setupOptions/dbus-n2k-tempSense/config
svc -t /service/dbus-n2k-tempSense
```

## 3. Was setup macht

* bereinigt CRLF, falls von Windows kopiert
* entfernt Reste der früheren `install.sh` (Symlinks, Zeilen in `rc.local`)
* installiert den Dienst: mit SetupHelper über SetupHelper, ohne SetupHelper
  selbst (Kopie nach `/opt/victronenergy/service` und `/service`)
* trägt sich in `/data/rc.local` ein, damit der Dienst nach einem
  Venus-OS-Update wiederkommt
* warnt, wenn `CHANNEL` fehlt oder nicht UP ist und **wenn
  `dbus-n2k-dimmer` sich dieselbe Busadresse wünscht**

### Nach einem Venus-OS-Update

Ein Update ersetzt alles außerhalb von `/data`, der Dienst muss danach neu
installiert werden. Das geschieht beim ersten Start von selbst. Mit SetupHelper
wartet `setup` erst, bis PackageManager mit seinen Paketen fertig ist, es kann
also ein paar Minuten dauern. Was dabei passiert ist, steht in
`/data/log/dbus-n2k-tempSense-setup.log`.

Bis Version 1.3 fehlte der Treiber mit SetupHelper nach jedem Update:
PackageManager übergeht Pakete mit `-temp` im Namen. Wer davon betroffen ist,
installiert einmal 1.4 oder neuer.

## 4. Nachsehen

```sh
svstat /service/dbus-n2k-tempSense
tail -F /var/log/dbus-n2k-tempSense/current | tai64nlocal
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
/data/dbus-n2k-tempSense/setup uninstall     # Dienst weg, Config bleibt
sh /data/dbus-n2k-tempSense/uninstall.sh     # restlos, auch localsettings
rm -rf /data/dbus-n2k-tempSense
```

`uninstall.sh` entfernt Dienst, Boot-Eintrag, Config, Logdateien **und die
Einträge in localsettings**.

Der letzte Punkt ist der, den man leicht übersieht: DeviceInstance, Namen, Typ,
Offset und die Ausblendungen liegen unter `/Settings/Devices/n2ktemp_…` und
überleben sonst jede Neuinstallation. Eine liegengebliebene DeviceInstance
sorgt dafür, dass derselbe Sensor in VRM als zweites Gerät auftaucht.

Kontrolle:

```sh
dbus -y | grep -i n2ktemp     # muss leer bleiben
ls /opt/victronenergy/service/ | grep n2k
```
