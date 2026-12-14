# GUI-Erweiterung für gui-v2

**Diese Erweiterung ist optional.** Der Treiber allein reicht schon, damit die
Sensoren im GX auftauchen — gui-v2 zeigt jeden Dienst der Klasse
`com.victronenergy.temperature` von sich aus an:

| Ort | Was man sieht | Datei in gui-v2 |
|---|---|---|
| **Füllstände → Umgebung** | Messuhr je Sensor, Temperatur und Feuchte | `pages/EnvironmentTab.qml` → `data/EnvironmentInputs.qml` |
| **Einstellungen → Geräteliste** | Sensor mit Messwerten | `pages/settings/devicelist/delegates/DeviceListDelegate_temperature.qml` |
| Detailseite dort | Status, Temperatur, Feuchte, Druck | `pages/settings/devicelist/temperature/PageTemperatureSensor.qml` |
| Deren „Setup" | Typ, Offset, Skalierung | `.../PageTemperatureSensorSetup.qml` |

Beides liest schlicht `FilteredDeviceModel { serviceTypes: ["temperature"] }`.
Nichts davon muss angefasst werden.

## Was die Erweiterung dann noch bringt

Zwei Dinge, die die Standardseiten nicht können:

1. **Herkunft sichtbar machen.** Quelladresse, Dateninstanz, Temperature
   Source, speisende PGN, der 64-Bit-NAME. Bei drei baugleichen Sensoren am
   selben Bus ist das der einzige Weg herauszufinden, welcher gerade welcher
   ist — die Standardseite zeigt dreimal denselben Modellnamen.

2. **Einzelne Sensoren ausblenden.** Ein Kombisensor, der Außenluft, Taupunkt
   und Hitzeindex meldet, füllt die Umgebungsseite sonst mit drei Messuhren,
   von denen zwei gerechnet sind. Der Schalter schreibt nach localsettings,
   der Treiber nimmt den Dienst daraufhin vom Bus.

   *Ohne* GUI-Erweiterung geht dasselbe über die Config
   (`/data/setupOptions/dbus-n2k-tempSense/config`):
   `EXTRA="--ignore-source 9 --ignore-source 12"`.

## Dateien

```
pages/settings/PageSettingsN2kTemperature.qml   Liste der Sensoren
pages/settings/PageN2kTemperatureSensor.qml     Detailseite eines Sensors
pages/settings/PageN2kTemperatureHidden.qml     ausgeblendete zurückholen
```

Ins gui-v2-Verzeichnis kopieren, gleiche Pfade.

## Einbinden

### 1. In `cmake/ModuleVenus_Sources.cmake`

Die Liste ist alphabetisch, die drei Zeilen gehören zwischen
`PageSettingsModbusTcpServices.qml` und `PageSettingsMqttDevices.qml`:

```diff
     pages/settings/PageSettingsModbusTcpServices.qml
+    pages/settings/PageN2kTemperatureHidden.qml
+    pages/settings/PageN2kTemperatureSensor.qml
+    pages/settings/PageSettingsN2kTemperature.qml
     pages/settings/PageSettingsMqttDevices.qml
```

Wird eine QML-Datei hier vergessen, landet sie nicht in der `qrc:`-Ressource.
Der Bau läuft trotzdem durch, und der Fehler zeigt sich erst beim Antippen des
Menüeintrags als leere Seite mit einer Zeile im Log.

### 2. In `pages/settings/PageSettingsIntegrations.qml`

Hinter dem Eintrag „Bluetooth Sensors", vor dem Abschnitt „Physical I/O":

```diff
 				VeQuickItem {
 					id: hasBluetoothSupport
 					uid: Global.venusPlatform.serviceUid + "/Network/HasBluetoothSupport"
 				}
 			}
 
+			ListNavigation {
+				//% "NMEA 2000 Temperature Sensors"
+				text: qsTrId("pagesettingsintegrations_n2k_temperature")
+				preferredVisible: n2kTemperatureSensors.count > 0
+				onClicked: Global.pageManager.pushPage("/pages/settings/PageSettingsN2kTemperature.qml", {"title": text})
+
+				// Der Eintrag erscheint nur, wenn der Treiber laeuft und
+				// wenigstens einen Sensor gefunden hat. Ein Menuepunkt, der
+				// auf einer leeren Liste endet, ist auf einem Schiff ohne
+				// solche Sensoren nur Ballast.
+				FilteredDeviceModel {
+					id: n2kTemperatureSensors
+
+					serviceTypes: ["temperature"]
+					childFilterIds: { "temperature": ["N2kSettingsId"] }
+					childFilterFunction: (device, childItems) => {
+						return !!childItems["N2kSettingsId"]?.value
+					}
+				}
+			}
+
 			SettingsListHeader {
 				//% "Physical I/O"
 				text: qsTrId("pagesettingsintegrations_physical_io")
```

### 3. Bauen und aufspielen

Wie bei der Dimmer-Erweiterung — der Ablauf ändert sich nicht.

## Zwei Punkte, die auf dem Gerät zu prüfen sind

* **Die Seite „Ausgeblendete Sensoren"** liest den Zweig
  `com.victronenergy.settings/Settings/Devices` über `VeQItemTableModel`. Das
  ist derselbe Mechanismus, den gui-v2 für die VE.CAN-Geräteliste benutzt, aber
  dort zeigt er auf einen Dienst, den das GUI ohnehin komplett abonniert. Ob
  der Einstellungsbaum tief genug geladen wird, ohne dass jemand ihn vorher
  angefasst hat, ist die eine Stelle, die ich nicht am Schreibtisch prüfen
  konnte. Bleibt die Liste leer, obwohl ein Sensor ausgeblendet ist: der
  Schalter lässt sich immer auch direkt setzen —

  ```sh
  dbus -y com.victronenergy.settings \
      /Settings/Devices/n2ktemp_4096AA009A4A0001_0_3/Enabled SetValue 1
  ```

* **`Units.formatNumber`** rundet auf die eingestellte Anzeigesprache. Bei
  Fahrenheit rechnet `VeQuickItem` mit `sourceUnit`/`displayUnit` bereits um —
  in der Liste steht also die umgerechnete Zahl, aber `Units.degreesSymbol`
  liefert nur das Gradzeichen ohne Einheitenbuchstaben. Wer C und F
  auseinanderhalten will, hängt in `PageSettingsN2kTemperature.qml` an die
  `secondaryText`-Formel noch
  `Units.defaultUnitString(Global.systemSettings.temperatureUnit)` an.

## Was die Erweiterung *nicht* tut

Sie legt keine eigene Seite im Hauptmenü an und keine Kachel auf der
Übersicht. Die Umgebungsseite gibt es schon, sie ist gut, und eine zweite
Liste derselben Sensoren daneben wäre nur Verdopplung.
