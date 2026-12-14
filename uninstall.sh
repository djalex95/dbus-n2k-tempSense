#!/bin/sh
#
# Entfernt dbus-n2k-tempSense restlos von einem GX-Geraet.
#
#   ssh root@<gx> "sh /data/dbus-n2k-tempSense/uninstall.sh"
#
# Raeumt auf:
#   * den laufenden Dienst
#   * beide Symlinks (/service und /opt/victronenergy/service)
#   * den Eintrag in /data/rc.local
#   * die Logdateien
#   * die Eintraege in localsettings - das ist der Teil, den man leicht
#     vergisst: DeviceInstance, Sensornamen, Typ, Offset und die
#     Ausblendungen stehen dort und ueberleben sonst jede
#     Neuinstallation. Und eine liegengebliebene DeviceInstance sorgt
#     dafuer, dass derselbe Sensor in VRM als zweites Geraet auftaucht.
#
# Das Verzeichnis /data/dbus-n2k-tempSense selbst bleibt stehen - dieses
# Skript liegt darin. Der Befehl zum Loeschen steht am Ende der Ausgabe.
#
NAME=dbus-n2k-tempSense
DIR=/data/$NAME

echo "== Dienst anhalten =="
svc -d "/service/$NAME" 2>/dev/null && echo "  angehalten" \
    || echo "  lief nicht"
sleep 2

echo
echo "== Symlinks entfernen =="
for l in "/service/$NAME" "/opt/victronenergy/service/$NAME"; do
    if [ -L "$l" ]; then
        rm -f "$l"
        echo "  $l"
    fi
done

echo
echo "== Eintrag aus /data/rc.local =="
RC=/data/rc.local
if [ -f "$RC" ] && grep -q "$NAME" "$RC"; then
    cp "$RC" "$RC.bak"
    # Erst den markierten Block, dann eventuelle Reste aelterer Fassungen.
    sed "/# >>> $NAME >>>/,/# <<< $NAME <<</d" "$RC" \
        | grep -v "$NAME" > "$RC.tmp"
    mv "$RC.tmp" "$RC"
    chmod +x "$RC"
    echo "  bereinigt (Sicherung: $RC.bak)"
else
    echo "  kein Eintrag gefunden"
fi

echo
echo "== Logdateien =="
if [ -d "/var/log/$NAME" ]; then
    rm -rf "/var/log/$NAME"
    echo "  /var/log/$NAME geloescht"
else
    echo "  keine gefunden"
fi

echo
echo "== Eintraege in localsettings =="
python3 - <<'EOF'
import sys
try:
    import dbus
except ImportError:
    print("  python3-dbus fehlt, uebersprungen")
    sys.exit(0)

PREFIX = "n2ktemp_"

try:
    bus = dbus.SystemBus()
    tree = bus.get_object("com.victronenergy.settings", "/Settings/Devices")
    values = tree.GetValue()
except Exception as e:
    print("  localsettings nicht erreichbar (%s)" % e)
    sys.exit(0)

paths = sorted({"/Settings/Devices/" + str(k)
                for k in values.keys() if str(k).startswith(PREFIX)})
if not paths:
    print("  nichts zu entfernen")
    sys.exit(0)

for p in paths:
    print("  %s" % p)

try:
    root = bus.get_object("com.victronenergy.settings", "/")
    res = root.RemoveSettings(dbus.Array(paths, signature="s"),
                              dbus_interface="com.victronenergy.Settings")
    bad = [p for p, r in zip(paths, res) if int(r) != 0]
    if bad:
        print("  nicht entfernt: %s" % ", ".join(bad))
    else:
        print("  %d Eintraege entfernt" % len(paths))
except Exception as e:
    print("  RemoveSettings ging nicht (%s)" % e)
    print("  Harmlos - die Eintraege belegen nur Platz. Von Hand:")
    print("    Settings -> Geraeteliste, oder /data/conf/settings.xml")
EOF

echo
echo "== Fertig =="
echo
echo "Die GUI-Erweiterung, falls installiert, sitzt NICHT hier - sie ist"
echo "in gui-v2 einkompiliert. Sie zeigt danach schlicht eine leere Liste."
echo
echo "Was noch dasteht, ist das Verzeichnis selbst. Zum Loeschen:"
echo
echo "  rm -rf $DIR"
echo
echo "Danach ist vom Treiber nichts mehr auf dem Geraet."
