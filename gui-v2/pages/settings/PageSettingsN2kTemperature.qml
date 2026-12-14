/*
** Erweiterung fuer gui-v2: NMEA-2000-Temperatursensoren.
** Gehoert zu dbus-n2k-tempSense.
**
** Diese Seite ist Kür, nicht Pflicht. Die Sensoren erscheinen auch ohne
** sie: auf der Seite Füllstände → Umgebung und in der Geräteliste, weil
** gui-v2 schlicht alle Dienste der Klasse "temperature" anzeigt.
**
** Was sie zusaetzlich kann:
**   * die NMEA-2000-Herkunft zeigen - Adresse, Instanz, Quelle, PGN.
**     Bei drei baugleichen Sensoren am selben Bus ist das der einzige
**     Weg, herauszufinden, welcher gerade welcher ist.
**   * einzelne Sensoren ausblenden. Ein Kombisensor, der Aussenluft,
**     Taupunkt und Hitzeindex meldet, wuerde die Umgebungsseite sonst
**     mit drei Messuhren fuellen, von denen zwei gerechnet sind.
*/

import QtQuick
import Victron.VenusOS

Page {
	id: root

	readonly property string settingsDevicesUid:
			Global.systemSettings.serviceUid + "/Settings/Devices"

	GradientListView {
		id: listView

		// Nur die Sensoren dieses Treibers. Ruuvi-Sensoren und die
		// Klemmen am Cerbo gehoeren hier nicht her - die haben ihre
		// eigenen, besseren Seiten.
		//
		// Gefiltert wird ueber /N2kSettingsId, das nur unser Treiber
		// anlegt. Ueber /Mgmt/ProcessName ginge es nicht: die
		// Filterfunktion kommt nur an direkte Kinder heran.
		model: FilteredDeviceModel {
			serviceTypes: ["temperature"]
			childFilterIds: { "temperature": ["N2kSettingsId"] }
			childFilterFunction: (device, childItems) => {
				return !!childItems["N2kSettingsId"]?.value
			}
		}

		header: PrimaryListLabel {
			//% "No NMEA 2000 temperature sensors found. Check that the driver is running and that it listens on the CAN interface the sensors are connected to."
			text: qsTrId("n2ktemp_none_found")
			preferredVisible: listView.count === 0
		}

		delegate: ListNavigation {
			id: sensorItem

			required property Device device

			text: sensorItem.device?.name ?? ""
			secondaryText: {
				const where = sourceName.value
						? "%1 · %2".arg(sourceName.value).arg(instanceText)
						: instanceText
				if (!temperature.valid) {
					//% "no data"
					return "%1 · %2".arg(qsTrId("n2ktemp_no_data")).arg(where)
				}
				return "%1%2 · %3"
						.arg(Units.formatNumber(temperature.value, 1))
						.arg(Units.degreesSymbol)
						.arg(where)
			}

			readonly property string instanceText:
					//% "Address %1"
					qsTrId("n2ktemp_address_n").arg("" + (sourceAddress.value ?? "?"))

			onClicked: {
				Global.pageManager.pushPage(
						"/pages/settings/PageN2kTemperatureSensor.qml",
						{
							"title": sensorItem.text,
							"bindPrefix": sensorItem.device.serviceUid,
							"settingsUid": root.settingsDevicesUid + "/"
									+ (settingsId.value || "")
						})
			}

			VeQuickItem {
				id: temperature
				uid: sensorItem.device.serviceUid + "/Temperature"
				sourceUnit: Units.unitToVeUnit(VenusOS.Units_Temperature_Celsius)
				displayUnit: Units.unitToVeUnit(Global.systemSettings.temperatureUnit)
			}
			VeQuickItem {
				id: sourceName
				uid: sensorItem.device.serviceUid + "/N2k/SourceName"
			}
			VeQuickItem {
				id: sourceAddress
				uid: sensorItem.device.serviceUid + "/N2k/SourceAddress"
			}
			VeQuickItem {
				id: settingsId
				uid: sensorItem.device.serviceUid + "/N2kSettingsId"
			}
		}

		footer: ListNavigation {
			//% "Hidden sensors"
			text: qsTrId("n2ktemp_hidden_sensors")
			//% "Sensors that were switched off on this page"
			caption: qsTrId("n2ktemp_hidden_sensors_caption")
			onClicked: Global.pageManager.pushPage(
					"/pages/settings/PageN2kTemperatureHidden.qml",
					{ "title": text })
		}
	}
}
