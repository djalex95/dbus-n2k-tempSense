/*
** Erweiterung fuer gui-v2: Detailseite eines NMEA-2000-Temperatursensors.
** Gehoert zu dbus-n2k-tempSense.
**
** Die Messwerte und die Standardeinstellungen (Typ, Offset, Skalierung)
** zeigt Venus OS schon selbst unter Einstellungen → Geräteliste. Diese
** Seite fasst sie mit der NMEA-2000-Herkunft zusammen und ergaenzt den
** Schalter zum Ausblenden.
**
** Ein Detail, das man leicht falsch macht: der Schalter "Anzeigen"
** schreibt nach localsettings, NICHT auf den Dienst. Er soll ja gerade
** den Dienst verschwinden lassen - ein Pfad auf einem Dienst, der sich
** selbst abmeldet, kann seine eigene Rueckkehr nicht mehr ausloesen.
*/

import QtQuick
import Victron.VenusOS

Page {
	id: root

	// Der D-Bus-Dienst des Sensors. Leer, solange er ausgeblendet ist.
	property string bindPrefix

	// Der zugehoerige Zweig in localsettings,
	// z. B. .../Settings/Devices/n2ktemp_4096AA009A4A0001_0_3
	property string settingsUid

	GradientListView {
		model: VisibleItemModel {

			ListSwitch {
				//% "Show this sensor"
				text: qsTrId("n2ktemp_show_sensor")
				//% "Hidden sensors disappear from the Levels page, the device list and VRM. Their settings are kept."
				caption: qsTrId("n2ktemp_show_sensor_caption")
				dataItem.uid: root.settingsUid + "/Enabled"
			}

			ListTextField {
				//% "Name"
				text: qsTrId("n2ktemp_name")
				dataItem.uid: root.settingsUid + "/CustomName"
				//% "Sensor name"
				placeholderText: qsTrId("n2ktemp_name_placeholder")
			}

			SettingsListHeader {
				//% "Measurements"
				text: qsTrId("n2ktemp_measurements")
				preferredVisible: temperature.valid
			}

			ListTemperature {
				text: CommonWords.temperature
				dataItem.uid: root.bindPrefix + "/Temperature"
				decimals: 1
				preferredVisible: dataItem.valid
			}

			ListQuantity {
				//% "Humidity"
				text: qsTrId("n2ktemp_humidity")
				dataItem.uid: root.bindPrefix + "/Humidity"
				unit: VenusOS.Units_Percentage
				preferredVisible: dataItem.valid
			}

			ListQuantity {
				//% "Pressure"
				text: qsTrId("n2ktemp_pressure")
				dataItem.uid: root.bindPrefix + "/Pressure"
				unit: VenusOS.Units_Hectopascal
				preferredVisible: dataItem.valid
			}

			ListText {
				text: CommonWords.status
				dataItem.uid: root.bindPrefix + "/Connected"
				preferredVisible: dataItem.valid
				secondaryText: dataItem.value === 1
						? CommonWords.connected
						//% "No data received"
						: qsTrId("n2ktemp_no_data_received")
			}

			SettingsListHeader {
				//% "Calibration"
				text: qsTrId("n2ktemp_calibration")
				preferredVisible: temperature.valid
			}

			// Typ, Offset und Skalierung sind Venus-Standardpfade der
			// Klasse "temperature". Der Treiber rechnet
			// Anzeige = Rohwert * Skalierung + Offset.
			ListRadioButtonGroup {
				text: CommonWords.type
				dataItem.uid: root.bindPrefix + "/TemperatureType"
				preferredVisible: dataItem.valid
				optionModel: [
					{ display: Global.environmentInputs.temperatureTypeToText(VenusOS.Temperature_DeviceType_Battery), value: VenusOS.Temperature_DeviceType_Battery },
					{ display: Global.environmentInputs.temperatureTypeToText(VenusOS.Temperature_DeviceType_Fridge), value: VenusOS.Temperature_DeviceType_Fridge },
					{ display: Global.environmentInputs.temperatureTypeToText(VenusOS.Temperature_DeviceType_Generic), value: VenusOS.Temperature_DeviceType_Generic },
					{ display: Global.environmentInputs.temperatureTypeToText(VenusOS.Temperature_DeviceType_Room), value: VenusOS.Temperature_DeviceType_Room },
					{ display: Global.environmentInputs.temperatureTypeToText(VenusOS.Temperature_DeviceType_Outdoor), value: VenusOS.Temperature_DeviceType_Outdoor },
					{ display: Global.environmentInputs.temperatureTypeToText(VenusOS.Temperature_DeviceType_WaterHeater), value: VenusOS.Temperature_DeviceType_WaterHeater },
					{ display: Global.environmentInputs.temperatureTypeToText(VenusOS.Temperature_DeviceType_Freezer), value: VenusOS.Temperature_DeviceType_Freezer },
				]
			}

			ListSpinBox {
				//% "Offset"
				text: qsTrId("n2ktemp_offset")
				dataItem.uid: root.bindPrefix + "/Offset"
				preferredVisible: dataItem.valid
				from: -100
				to: 100
				stepSize: 0.1
				decimals: 1
			}

			ListSpinBox {
				//% "Scale"
				text: qsTrId("n2ktemp_scale")
				dataItem.uid: root.bindPrefix + "/Scale"
				preferredVisible: dataItem.valid
				from: 0.1
				to: 10
				stepSize: 0.1
				decimals: 1
			}

			SettingsListHeader {
				//% "NMEA 2000"
				text: qsTrId("n2ktemp_nmea2000")
				preferredVisible: sourceAddress.valid
			}

			ListText {
				//% "CAN interface"
				text: qsTrId("n2ktemp_can_interface")
				dataItem.uid: root.bindPrefix + "/N2k/Channel"
				preferredVisible: dataItem.valid
			}

			ListText {
				//% "Source address"
				text: qsTrId("n2ktemp_source_address")
				dataItem.uid: root.bindPrefix + "/N2k/SourceAddress"
				preferredVisible: dataItem.valid
			}

			ListText {
				//% "Data instance"
				text: qsTrId("n2ktemp_data_instance")
				dataItem.uid: root.bindPrefix + "/N2k/Instance"
				preferredVisible: dataItem.valid
			}

			ListText {
				//% "Temperature source"
				text: qsTrId("n2ktemp_temperature_source")
				preferredVisible: sourceName.valid
				secondaryText: "%1 (%2)".arg(sourceName.value || "")
						.arg(sourceNumber.value ?? "")
			}

			ListText {
				//% "PGN"
				text: qsTrId("n2ktemp_pgn")
				dataItem.uid: root.bindPrefix + "/N2k/Pgn"
				preferredVisible: dataItem.valid
			}

			ListText {
				//% "NMEA 2000 NAME"
				text: qsTrId("n2ktemp_n2k_name")
				dataItem.uid: root.bindPrefix + "/N2k/Name"
				preferredVisible: dataItem.valid
			}

			SettingsListHeader {
				//% "Device"
				text: qsTrId("n2ktemp_device")
				preferredVisible: productName.valid
			}

			ListText {
				//% "Product"
				text: qsTrId("n2ktemp_product")
				dataItem.uid: root.bindPrefix + "/ProductName"
				preferredVisible: dataItem.valid
			}

			ListText {
				//% "Firmware version"
				text: qsTrId("n2ktemp_firmware_version")
				dataItem.uid: root.bindPrefix + "/FirmwareVersion"
				preferredVisible: dataItem.valid
			}

			ListText {
				//% "Serial number"
				text: qsTrId("n2ktemp_serial")
				dataItem.uid: root.bindPrefix + "/Serial"
				preferredVisible: dataItem.valid
			}

			ListText {
				//% "VRM instance"
				text: qsTrId("n2ktemp_vrm_instance")
				dataItem.uid: root.bindPrefix + "/DeviceInstance"
				preferredVisible: dataItem.valid
			}
		}
	}

	VeQuickItem {
		id: temperature
		uid: root.bindPrefix + "/Temperature"
	}
	VeQuickItem {
		id: sourceAddress
		uid: root.bindPrefix + "/N2k/SourceAddress"
	}
	VeQuickItem {
		id: sourceName
		uid: root.bindPrefix + "/N2k/SourceName"
	}
	VeQuickItem {
		id: sourceNumber
		uid: root.bindPrefix + "/N2k/Source"
	}
	VeQuickItem {
		id: productName
		uid: root.bindPrefix + "/ProductName"
	}
}
