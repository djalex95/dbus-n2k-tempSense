# dbus-n2k-tempSense

Bringt NMEA-2000-Temperatursensoren als `com.victronenergy.temperature` auf den
D-Bus eines GX-Geräts. Danach stehen sie in Venus OS unter
**Füllstände → Umgebung** und in der **Geräteliste**, werden in VRM
aufgezeichnet und lassen sich als Quelle für die Relaissteuerung wählen.

Schwestertreiber zu `dbus-n2k-dimmer`, gleiche Bauweise, gleiche
CAN-Schicht — beide laufen problemlos nebeneinander am selben Bus.

## Warum das nötig ist

Venus OS wertet am NMEA-2000-Eingang nur wenige Gerätearten aus. Tankgeber
(PGN 127505) und GPS sind dabei — Victron listet sie in „Connecting supported
non-Victron products" ausdrücklich auf. Temperatursensoren sind es nicht: die
Umwelt-PGNs 130310 bis 130316 landen im GX schlicht nirgends. Ein Sensor, den
jedes 200-Euro-Plotter-Display anzeigt, bleibt am Cerbo unsichtbar.

Ein eigener D-Bus-Dienst umgeht das. Er hängt an keiner Zulassung und an keiner
Hersteller-ID — und weil `com.victronenergy.temperature` eine Venus-Standard-
klasse ist, muss danach nichts weiter angepasst werden. Beide Oberflächen,
VRM und die Relaislogik kennen sie bereits.

## Wie es arbeitet

1. Der Treiber beansprucht eine **eigene Adresse** auf dem CAN-Bus
   (ISO Address Claim, Standardwunsch 201). Auch ein reiner Mitleser braucht
   sie: ohne beanspruchte Adresse darf er keine ISO-Requests schicken, und
   ohne Requests bekommt er weder den 64-Bit-NAME (60928) noch den Modellnamen
   (126996). Die Sensoren hießen sonst dauerhaft „NMEA 2000 Temperatursensor".
2. Er hört mit und legt für jede Kombination aus **Knoten, Dateninstanz und
   Temperaturquelle** einen eigenen Dienst an. Nach `REGISTER_DELAY`
   Sekunden — voreingestellt 3 — geht der Dienst auf den Bus, damit
   `/DeviceInstance` und `/ProductName` stehen, *bevor* Venus ihn sieht.
3. **Feuchte (130313) und Druck (130314)** hängt er an den Temperaturdienst
   mit derselben Instanz, statt dafür eigene Geräte anzulegen.
4. Gesendet wird nichts außer Address Claim und ISO-Request. Ein Sensor wird
   gelesen, nie gestellt.

Als stabiler Schlüssel dient der **64-Bit-NAME**, nicht die Quelladresse.
Zieht ein Knoten nach einem Adresskonflikt um, folgt der Dienst ihm, ohne dass
in VRM ein neues Gerät entsteht.

## Ausgewertete PGNs

| PGN | Name | Was daraus wird |
|---|---|---|
| **130316** | Temperature, Extended Range | Temperatur, 0,001 K, praktisch unbegrenzter Bereich |
| 130312 | Temperature *(veraltet)* | Temperatur, 0,01 K, Bereich endet bei ~382 °C |
| 130311 | Environmental Parameters | Temperatur + Feuchte + Luftdruck in einer Nachricht |
| 130310 | Environmental Parameters *(obsolet)* | Wasser- **und** Lufttemperatur → zwei Messstellen |
| 130313 | Humidity | `/Humidity` am Dienst mit derselben Instanz |
| 130314 | Actual Pressure | `/Pressure` am Dienst mit derselben Instanz |

Die Feldlayouts stammen aus der offenen **Canboat**-Datenbank, nicht aus der
lizenzierten NMEA-2000-Spezifikation.

Sendet ein Gerät dieselbe Messung als 130312 *und* 130316, gewinnt 130316 und
es entsteht trotzdem nur ein Dienst. Das ist kein Sonderfall: viele Sensoren
senden beides, um alte Plotter zu bedienen.

In NMEA 2000 heißt der höchste Rohwert „nicht verfügbar" und der zweithöchste
„außerhalb des Messbereichs". Beides ist kein Messwert und wird zu einem leeren
Feld — genau das ist der Unterschied zwischen einer leeren Anzeige und einer
gemeldeten Temperatur von 1650 °C.

## Temperaturquellen

Das Feld *Source* in 130312/130316 bestimmt den Vorgabenamen und den
Victron-Typ. Der Typ lässt sich im GUI jederzeit ändern.

| Nr. | Quelle | Vorgabename | `/TemperatureType` |
|---|---|---|---|
| 0 | Sea | Seewasser | 2 generisch |
| 1 | Outside | Außen | 4 außen |
| 2 | Inside | Innen | 3 Raum |
| 3 | Engine Room | Maschinenraum | 3 Raum |
| 4 | Main Cabin | Salon | 3 Raum |
| 5 | Live Well | Hälterbecken | 2 generisch |
| 6 | Bait Well | Köderbecken | 2 generisch |
| 7 | Refrigeration | Kühlschrank | 1 Kühlschrank |
| 8 | Heating System | Heizung | 5 Warmwasser |
| 9 | Dew Point | Taupunkt | 4 außen ¹ |
| 10 | Apparent Wind Chill | Windchill (scheinbar) | 4 außen ¹ |
| 11 | Theoretical Wind Chill | Windchill (theoretisch) | 4 außen ¹ |
| 12 | Heat Index | Hitzeindex | 4 außen ¹ |
| 13 | Freezer | Gefrierschrank | 6 Gefrierschrank |
| 14 | Exhaust Gas | Abgas | 2 generisch |
| 15 | Shaft Seal | Wellendichtung | 2 generisch |

¹ **Standardmäßig übersprungen.** Das sind keine Messungen, sondern Rechnungen
aus Temperatur und Feuchte. Als eigene Messuhr auf der Umgebungsseite sind sie
meist nur Ballast. Mit `--with-computed` kommen sie doch.

Venus OS kennt nur die sieben Typen oben — für Abgas oder Wellendichtung gibt
es nichts Passenderes als „generisch".

## Was auf dem D-Bus entsteht

```
com.victronenergy.temperature.n2k_can8_4096AA009A4A0001_0_3
  /Temperature          62.3        °C, nach Offset und Skalierung
  /TemperatureType      3           schreibbar
  /Status               0           0 = Ok, 4 = keine Daten oder kein gültiger Wert
  /Offset               0.0         schreibbar
  /Scale                1.0         schreibbar
  /Humidity             55.0        nur wenn der Sensor sie sendet
  /Pressure             1013        hPa, dito
  /CustomName           Maschinenraum
  /Connected            1
  /DeviceInstance       60
  /N2kSettingsId        n2ktemp_4096AA009A4A0001_0_3
  /N2k/SourceAddress    30
  /N2k/Instance         0
  /N2k/Source           3
  /N2k/SourceName       Maschinenraum
  /N2k/Pgn              130316
  /N2k/Name             4096AA009A4A0001
  /N2k/Channel          can8
```

`Anzeige = Rohwert × Scale + Offset`, genau wie bei Victrons eigenem
`dbus-adc`. Die Setup-Seite der Oberfläche bietet beides von selbst an, sobald
die Pfade da sind.

Alles, was der Benutzer verstellt — Name, Typ, Offset, Skalierung, Ausblenden —
liegt in **localsettings** unter
`/Settings/Devices/n2ktemp_<NAME>_<Instanz>_<Quelle>/`. Es überlebt damit einen
Neustart und steckt in einem Backup des GX. Nicht in einer eigenen Datei.

## Wenn ein Sensor ausfällt

Mit Absicht getrennt:

* Nach **60 s** ohne Daten: `/Connected` = 0, `/Status` = 4, Messwerte leer.
  Ein Wert von gestern, der aussieht wie einer von jetzt, ist schlimmer als
  gar keiner.
* Meldet der Sensor selbst „nicht verfügbar“ (ab Treiber 1.3): `/Temperature` sofort leer,
  `/Status` = 4, `/Connected` bleibt 1. So meldet der LevelSense-Füllstandsensor ab
  Firmware 2.3.2 einen Ausfall seines Messsensors.
* Nach **15 min**: der Dienst verschwindet ganz.

Der große Abstand ist der Punkt. Ein Sensor, der beim Ablegen kurz vom Strom
fällt, soll nicht als neues Gerät in VRM wiederkommen.

## Einstellungen

Alles in `/data/setupOptions/dbus-n2k-tempSense/config` (beim ersten Install
aus `config.default` angelegt, ein Update überschreibt sie nicht), danach
`svc -t /service/dbus-n2k-tempSense`. Installation: [INSTALL.md](INSTALL.md).

| Schlüssel | Vorgabe | |
|---|---|---|
| `CHANNEL` | `can8` | CAN-Schnittstelle. `ip -br link \| grep can` |
| `ADDRESS` | `201` | Wunschadresse auf dem Bus. **`dbus-n2k-dimmer` benutzt 200.** |
| `BASE_INSTANCE` | `60` | Start-DeviceInstance. Der Dimmer beginnt bei 50. |
| `EXTRA` | — | siehe unten |

In `EXTRA`:

| Argument | |
|---|---|
| `-d` | ausführliches Log |
| `--only 30` | nur diese Quelladresse auswerten, mehrfach angebbar |
| `--ignore-source 9` | diese Temperature Source überspringen |
| `--with-computed` | Taupunkt, Windchill und Hitzeindex doch anlegen |
| `--key-by-address` | Notbehelf bei doppeltem NAME, siehe unten |
| `--product-id 0xA162` | ProductId der erzeugten Dienste |

Zur ProductId: `0xA162` ist die, die Venus OS selbst für einen generischen
Temperatureingang benutzt. Damit lösen beide Oberflächen und VRM einen
sinnvollen Produktnamen auf, statt eine unbekannte Zahl anzuzeigen.

## Eine eigene D-Bus-Verbindung je Dienst

Der Treiber legt für **jeden** Sensor eine eigene `dbus.bus.BusConnection` an,
statt sich `dbus.SystemBus()` zu teilen. Das ist keine Vorsicht, sondern
Pflicht:

* `dbus.SystemBus()` und `dbus.SessionBus()` sind Singletons — jeder Aufruf
  liefert dieselbe Verbindung.
* `VeDbusService` exportiert in seinem Konstruktor bedingungslos ein Objekt
  auf dem Pfad `/` (`VeDbusRootExport` in `vedbus.py`).
* Ein Objektpfad darf pro Verbindung nur einmal vergeben sein.

Der **zweite** Dienst auf derselben Verbindung scheitert deshalb mit

```
KeyError: Can't register the object-path handler for '/': there is already a handler
```

Tückisch daran ist, dass der erste Sensor tadellos läuft. Mit einem einzigen
Gerät am Bus fällt nichts auf; das Problem beginnt exakt beim zweiten.
`velib_python` macht es in `dbusmonitor.py` genauso — eigene `BusConnection`
statt des geteilten Singletons.

Für `localsettings` gilt das nicht: `SettingsDevice` liest nur und exportiert
nichts, das bleibt auf der gemeinsamen Verbindung.

> Wer denselben Aufbau anderswo verwendet: `dbus-n2k-dimmer` hat mit
> `SERVICE_CLASS=both` dieselbe Konstruktion — zwei `VeDbusService` auf einer
> Verbindung. Dort wartet derselbe Fehler.

## Es erscheint nur einer von mehreren baugleichen Sensoren

Dann senden sie mit **demselben 64-Bit-NAME**. Der Treiber legt daraufhin nur
ein Gerät an — und das ist kein Fehler, sondern die Norm: nach ISO 11783 *ist*
der NAME die Identität eines Knotens. Kein normgerechter Verbraucher kann zwei
Geräte auseinanderhalten, die denselben behaupten. Auffällig ist der Fehler
kaum, weil sich die beiden nicht einmal um die Adresse streiten, solange sie
auf verschiedenen sitzen.

Der Treiber erkennt es und schreibt eine Warnung ins Log:

```sh
grep -i "demselben" /var/log/dbus-n2k-tempSense/current
```

Erkannt wird an der *Richtung* der Adresswechsel: ein echter Umzug geht einmal
von alt nach neu und bleibt dort, zwei Geräte wechseln sich bei fast jeder
Meldung ab. Ein normaler Adressumzug löst deshalb keinen Fehlalarm aus.

Die beiden NAMEs direkt vergleichen — Adress-Claims sind PGN 60928, in der
CAN-ID als `EEFF` erkennbar, die acht Datenbytes sind der NAME:

```sh
candump can8 | grep -i eeff
```

Der Treiber fragt sie alle 30 s global ab, es dauert also höchstens so lange.

**Die richtige Lösung liegt im Sensor**: eine eindeutige Unique Number (die
unteren 21 Bit des NAME) oder wenigstens eine andere Device Instance — die
steckt in den Bits 32–39 und macht den NAME ebenfalls verschieden.

**Der Notbehelf** ist `--key-by-address` in `EXTRA`. Damit hängen die Sensoren
an ihrer Busadresse statt am NAME. Der Preis steht in der Sache selbst: zieht
ein Knoten nach einem Adresskonflikt um, gilt er als neues Gerät — neuer
Eintrag in localsettings, neue DeviceInstance, in VRM ein zweites Gerät. Die
Einstellungen liegen dann unter `n2ktempadr_<Adresse>_…` statt
`n2ktemp_<NAME>_…`; beim Zurückschalten fängt die Konfiguration also wieder
bei null an.

## Zwei Treiber am selben Bus

Läuft `dbus-n2k-dimmer` auf demselben GX, ist zweierlei zu beachten, und
`setup` warnt beim Installieren, wenn beide dieselbe Adresse wollen:

* **Verschiedene Wunschadressen.** 200 für den Dimmer, 201 hier.
* **Verschiedene NAMEs.** Beide bauen ihren NAME aus der Maschinen-ID des GX.
  Dieser Treiber verrechnet sie zusätzlich mit einem Salt. Ohne das hätten
  beide denselben NAME — und zwei Knoten mit gleichem NAME können einen
  Adresskonflikt nicht mehr auflösen, weil keiner von beiden ausweicht.

## GUI

Für die Anzeige ist **nichts zu tun**. gui-v2 zeigt jeden
`com.victronenergy.temperature`-Dienst von sich aus auf
**Füllstände → Umgebung** und in der Geräteliste; gui-v1 kennt die Klasse
ebenfalls und listet sie.

Die optionale Erweiterung in `gui-v2/` fügt eine Einstellungsseite hinzu, die
die NMEA-2000-Herkunft zeigt und einzelne Sensoren ausblenden kann. Details in
[`gui-v2/README.md`](gui-v2/README.md).

## Testen

Ohne CAN, ohne D-Bus, ohne Venus OS:

```sh
python3 test_n2k_can.py     # PGN-Dekoder, Fast Packet, NAME
python3 test_driver.py      # Treiberlogik gegen Attrappen
python3 test_setup.py       # setup: Installation, Venus-OS-Update (braucht bash)
```

`test_driver.py` prüft genau das, was am Schreibtisch nicht auffällt und auf
dem Boot weh tut: doppelte Geräte, wenn ein Sensor zwei PGNs sendet;
eingefrorene Messwerte bei Ausfall; Gerätewechsel in VRM bei Adresswechsel.

Mit virtuellem Bus, aber ohne Sensoren:

```sh
sudo modprobe vcan
sudo ip link add dev vcan0 type vcan && sudo ip link set up vcan0

python3 n2k_sim.py --channel vcan0 &
python3 dbus_n2k_tempsense.py --channel vcan0 --session-bus -d
```

Der Simulator spielt drei Knoten: einen Kombisensor mit 130316 und 130311,
einen Kühl-/Gefriersensor mit zwei Instanzen und einen alten, der nur 130312
und 130310 spricht. Er beantwortet auch ISO-Requests — sonst blieben die
Geräte namenlos, und genau dieser Fehler fällt am echten Bus nie auf, weil
dort jedes Gerät antwortet.

`n2k_sim.py` ohne `--channel` gibt die Frames nur aus, statt zu senden.

> Auf dem GX niemals auf den echten VE.Can-Port legen — dort hängen Geräte,
> die auf einen fremden Address Claim reagieren.

## Busdiagnose

`n2k_scan.py` hört rein passiv mit — kein Address Claim, kein einziges
gesendetes Frame — und läuft gefahrlos neben dem Treiber:

```sh
python3 /data/dbus-n2k-tempSense/n2k_scan.py --channel can8
```

Es zeigt in einem Durchlauf alle Knoten mit NAME, Unique Number, Hersteller,
Funktion, Klasse und Device Instance; welche PGNs jede Adresse sendet und wie
oft; jede Temperaturmessung mit Instanz, Quelle und Wert; und **welche Dienste
der Treiber daraus machen würde — samt Begründung, wenn er eine Messung
verwirft.**

Damit ist die Frage „warum taucht Sensor X nicht auf" ohne Raten zu
beantworten. Genau drei Antworten sind möglich, und der Bericht sagt welche:

* der Sensor sendet gar keine Temperatur-PGN,
* er sendet etwas anderes als gedacht (andere Instanz, andere Quelle),
* oder der Treiber verwirft sie aus einem benannten Grund.

Weicht das Ergebnis von `dbus -y | grep temperature` ab, liegt es nicht am
Bus, sondern am Treiber — dann hilft das Log weiter.

## Wenn nichts erscheint

```sh
svstat /service/dbus-n2k-tempSense
tail -F /var/log/dbus-n2k-tempSense/current
dbus -y | grep temperature
```

Der häufigste Fall ist die falsche Schnittstelle. Welche CAN-Ports es gibt und
ob dort überhaupt etwas läuft:

```sh
ip -br link | grep can
candump can8 | head -40
```

Kommen dort Frames mit `1FD0C` (130316) oder `1FD08` (130312) in der ID, sendet
mindestens ein Sensor. Kommt gar nichts, ist es kein Softwareproblem — dann
stimmt Port, Bitrate oder Verkabelung nicht.

Im Vordergrund laufen lassen zeigt den Rest:

```sh
svc -d /service/dbus-n2k-tempSense
python3 /data/dbus-n2k-tempSense/dbus_n2k_tempsense.py --channel can8 -d
```

## Grenzen

* **Nur lesen.** 130316 hat ein Feld „Set Temperature", aber das gehört dem
  Gerät, das regelt, nicht einem Anzeigegerät. Der Treiber schreibt es nicht.
* **Keine Alarme.** `/Alarms/...` legt er nicht an. Wer eine Warnung bei zu
  hoher Motortemperatur will, nimmt die Relaisfunktion von Venus OS — die kann
  diese Sensoren als Quelle wählen, sobald sie auf dem Bus stehen.
* **130313 und 130314 werden über die Instanz zugeordnet**, nicht über ihr
  Quellenfeld. Deren *Source* ist eine eigene Aufzählung („innen"/„außen") und
  hat mit der Temperature Source nichts zu tun; darüber zuzuordnen wäre
  geraten. Über die Instanz ist es das nicht: die Norm meint damit denselben
  physischen Messpunkt. Sendet ein Gerät Feuchte mit einer Instanz, unter der
  es keine Temperatur sendet, bleibt sie liegen.
* **130311 hat kein Instanzfeld.** Der Treiber setzt die Instanz auf 0. Das ist
  der Grund, warum ein Sensor, der zusätzlich 130316 mit Instanz 0 sendet,
  sauber zu einem einzigen Gerät zusammenfällt.
