/*
** Erweiterung fuer gui-v2: ausgeblendete NMEA-2000-Temperatursensoren.
** Gehoert zu dbus-n2k-tempSense.
**
** Diese Liste liest aus localsettings, nicht von den D-Bus-Diensten -
** und das ist der ganze Punkt: ein ausgeblendeter Sensor HAT keinen
** Dienst mehr. Wuerde die Seite die Dienste lesen, waere das Ausblenden
** eine Einbahnstrasse und der Sensor nur noch ueber SSH zurueckzuholen.
**
** Der Treiber legt fuer jeden je gesehenen Sensor einen Zweig
** /Settings/Devices/n2ktemp_<NAME>_<Instanz>_<Quelle>/ an, mit
** CustomName, Description und Enabled.
*/

import QtQuick
import Victron.VenusOS

Page {
	id: root

	GradientListView {
		id: listView

		model: VeQItemSortTableModel {
			dynamicSortFilter: true
			filterRole: VeQItemTableModel.UniqueIdRole
			filterRegExp: "/n2ktemp_"
			model: VeQItemTableModel {
				uids: [ Global.systemSettings.serviceUid + "/Settings/Devices" ]
				flags: VeQItemTableModel.AddChildren
						| VeQItemTableModel.AddNonLeaves
						| VeQItemTableModel.DontAddItem
			}
		}

		header: PrimaryListLabel {
			//% "No sensors are hidden."
			text: qsTrId("n2ktemp_nothing_hidden")
			preferredVisible: listView.count === 0
		}

		delegate: ListSwitch {
			id: hiddenItem

			required property VeQItem item
			readonly property string uid: item.uid

			// Nur die wirklich ausgeblendeten. Die aktiven stehen schon
			// auf der Seite davor, dort mit Messwert.
			preferredVisible: enabledItem.valid && enabledItem.value === 0

			//% "Unnamed sensor"
			text: nameItem.value || descriptionItem.value || qsTrId("n2ktemp_unnamed")
			secondaryText: nameItem.value ? (descriptionItem.value || "") : ""
			dataItem.uid: hiddenItem.uid + "/Enabled"

			VeQuickItem {
				id: enabledItem
				uid: hiddenItem.uid + "/Enabled"
			}
			VeQuickItem {
				id: nameItem
				uid: hiddenItem.uid + "/CustomName"
			}
			VeQuickItem {
				id: descriptionItem
				uid: hiddenItem.uid + "/Description"
			}
		}
	}
}
