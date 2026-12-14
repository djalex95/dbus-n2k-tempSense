#!/bin/sh
#
# Installiert dbus-n2k-tempSense auf einem GX-Geraet.
#
#   scp -r dbus-n2k-tempSense root@<gx>:/data/
#   ssh root@<gx> "sh /data/dbus-n2k-tempSense/install.sh"
#
# Drei Dinge, die man auf Venus OS wissen muss:
#
#   * /data ueberlebt Firmware-Updates, alles andere nicht.
#
#   * Der Symlink fuer den DAUERHAFTEN Start gehoert nach
#     /opt/victronenergy/service. (Victron hat das am 01.06.2024 in der
#     Doku korrigiert - vorher stand dort /service.)
#
#   * /service ist ein tmpfs und wird nur beim Booten aus
#     /opt/victronenergy/service befuellt. Ein Symlink, den man dort
#     nachtraeglich anlegt, bewirkt bis zum Neustart gar nichts. Fuer den
#     SOFORTIGEN Start braucht es deshalb zusaetzlich einen Symlink in
#     /service - der verschwindet beim Neustart wieder, und genau dann
#     uebernimmt der aus /opt/victronenergy/service.
#
set -e

DIR=/data/dbus-n2k-tempSense
NAME=dbus-n2k-tempSense

if [ ! -d "$DIR" ]; then
    echo "FEHLER: $DIR gibt es nicht. Erst das Verzeichnis dorthin kopieren."
    exit 1
fi

# --- Zeilenenden ------------------------------------------------------
# Wer von Windows kopiert, bringt gerne CRLF mit. Der Kernel sucht dann
# einen Interpreter namens "/bin/sh\r" und meldet nur "not found".
#
# Geprueft wird mit grep und nicht mit "head -c": Venus OS bringt BusyBox
# mit, und dessen head kennt weder -c noch die Kurzform -1. Das faellt
# nicht auf, solange man auf einem PC testet, und ueberschuettet einen auf
# dem GX mit Usage-Meldungen.
CR=$(printf '\r')
for f in "$DIR/service/run" "$DIR/service/log/run" "$DIR/install.sh" \
         "$DIR/uninstall.sh" "$DIR/config"; do
    if [ -f "$f" ] && grep -q "$CR" "$f" 2>/dev/null; then
        echo "CRLF in $f gefunden, wird bereinigt."
        tr -d '\r' < "$f" > "$f.tmp" && mv "$f.tmp" "$f"
    fi
done

chmod +x "$DIR/dbus_n2k_tempsense.py" "$DIR/service/run" "$DIR/service/log/run"
[ -f "$DIR/uninstall.sh" ] && chmod +x "$DIR/uninstall.sh"
[ -f "$DIR/n2k_sim.py" ] && chmod +x "$DIR/n2k_sim.py"

# --- Abhaengigkeiten pruefen ------------------------------------------
echo
echo "Pruefe Abhaengigkeiten ..."
python3 - <<'EOF' || echo "  ^ fehlende Module - der Dienst wird so nicht starten"
import sys
ok = True
for mod in ("dbus", "gi.repository"):
    try:
        __import__(mod)
        print("  ok   %s" % mod)
    except Exception as e:
        ok = False
        print("  FEHLT %s (%s)" % (mod, e))
sys.exit(0 if ok else 1)
EOF

VELIB=/opt/victronenergy/dbus-systemcalc-py/ext/velib_python
if [ -d "$DIR/ext/velib_python" ]; then
    echo "  ok   velib_python (mitgelieferte Kopie)"
elif [ -d "$VELIB" ]; then
    echo "  ok   velib_python ($VELIB)"
else
    echo "  FEHLT velib_python. Kopie holen:"
    echo "        git clone https://github.com/victronenergy/velib_python \\"
    echo "                  $DIR/ext/velib_python"
fi

# --- Eigene Tests -----------------------------------------------------
# Laufen ohne CAN und ohne D-Bus. Wenn sie hier durchfallen, stimmt etwas
# mit der Kopie nicht - dann lohnt es sich nicht, weiterzusuchen.
if [ -f "$DIR/test_n2k_can.py" ]; then
    echo
    echo "Selbsttest ..."
    ( cd "$DIR" && python3 test_n2k_can.py | tail -1 )
fi

# --- CAN-Schnittstellen -----------------------------------------------
CHANNEL=can0
ADDRESS=201
[ -f "$DIR/config" ] && . "$DIR/config"

echo
echo "CAN-Schnittstellen auf diesem Geraet:"
ip -br link 2>/dev/null | grep -i can || echo "  keine gefunden (!)"
echo
echo "Eingestellt ist CHANNEL=$CHANNEL (in $DIR/config)."
if ip -br link 2>/dev/null | grep -q "^$CHANNEL "; then
    echo "  ok   $CHANNEL existiert."
    ip -br link 2>/dev/null | grep "^$CHANNEL " | grep -qi " UP " \
        || echo "  ACHTUNG: $CHANNEL ist nicht UP."
else
    echo "  FEHLER: $CHANNEL gibt es nicht. Bitte in $DIR/config korrigieren."
fi

# --- Adresskonflikt mit dem Dimmertreiber ------------------------------
# Beide Treiber am selben Bus mit derselben Wunschadresse waere ein
# vermeidbarer Fehlstart.
if [ -f /data/dbus-n2k-dimmer/config ]; then
    # Nur die erste Zuweisung nehmen, und das ohne "head -1" - BusyBox
    # kennt die Kurzform nicht. Das "q" in sed beendet nach dem ersten
    # Treffer.
    #
    # Das "|| true" ist kein Aberglaube: das Skript laeuft unter set -e,
    # und eine fehlgeschlagene Kommandosubstitution wuerde die ganze
    # Installation abbrechen - wegen einer reinen Hinweisausgabe.
    OTHER=$(sed -n 's/^ADDRESS=\([0-9][0-9]*\).*/\1/p;/^ADDRESS=/q' \
            /data/dbus-n2k-dimmer/config 2>/dev/null || true)
    [ -z "$OTHER" ] && OTHER=200
    echo
    if [ "$OTHER" = "$ADDRESS" ]; then
        echo "  ACHTUNG: dbus-n2k-dimmer wuenscht sich ebenfalls Adresse"
        echo "           $ADDRESS. Bitte in $DIR/config eine andere setzen."
    else
        echo "  ok   dbus-n2k-dimmer benutzt Adresse $OTHER, wir $ADDRESS."
    fi
fi

# --- Log-Verzeichnis --------------------------------------------------
mkdir -p "/var/log/$NAME"

# --- Symlinks ---------------------------------------------------------
# dauerhaft: ueberlebt den Neustart
ln -sfn "$DIR/service" "/opt/victronenergy/service/$NAME"
# sofort: startet den Dienst jetzt, ohne Neustart
[ -d /service ] && ln -sfn "$DIR/service" "/service/$NAME"

# --- Firmware-Update ueberleben ---------------------------------------
# Ein Update ersetzt /opt komplett, der Symlink dort ist danach weg.
# /data und /data/rc.local bleiben - also traegt sich der Treiber dort ein.
#
# Der Eintrag legt BEIDE Symlinks an, und das mit Absicht:
#   /opt/victronenergy/service  fuer alle spaeteren Starts
#   /service                    fuer genau diesen Start
# Denn /service ist ein tmpfs, das beim Booten einmalig aus
# /opt/victronenergy/service befuellt wird. Laeuft rc.local erst nach
# diesem Kopiervorgang, wuerde ein Eintrag allein in /opt den Dienst erst
# beim uebernaechsten Start hochbringen.
RC=/data/rc.local
touch "$RC"
chmod +x "$RC"

# Alten Block entfernen, damit ein erneuter Lauf nichts doppelt eintraegt
# und eine aeltere, unvollstaendige Fassung ersetzt wird.
if grep -q "$NAME" "$RC" 2>/dev/null; then
    cp "$RC" "$RC.bak"
    sed "/# >>> $NAME >>>/,/# <<< $NAME <<</d" "$RC" \
        | grep -v "$NAME" > "$RC.tmp"
    mv "$RC.tmp" "$RC"
    chmod +x "$RC"
fi

cat >> "$RC" <<EOF

# >>> $NAME >>>
if [ -d $DIR/service ]; then
    ln -sfn $DIR/service /opt/victronenergy/service/$NAME
    [ -d /service ] && ln -sfn $DIR/service /service/$NAME
fi
# <<< $NAME <<<
EOF
echo
echo "Eintrag in $RC gesetzt (haengt den Dienst nach jedem Update wieder ein)."

# --- Ergebnis ---------------------------------------------------------
echo
echo "Warte auf den Dienst ..."
sleep 6
if svstat "/service/$NAME" 2>/dev/null; then
    :
else
    echo "  svstat kennt /service/$NAME noch nicht."
fi

echo
echo "  Status:      svstat /service/$NAME"
echo "  Log:         tail -F /var/log/$NAME/current"
echo "  Neustart:    svc -t /service/$NAME"
echo "  Abschalten:  svc -d /service/$NAME"
echo
echo "  Einstellungen: $DIR/config"
echo
echo "Gefundene Sensoren auf dem D-Bus:"
echo "  dbus -y | grep temperature"
echo
echo "Im GUI stehen sie danach unter"
echo "  Füllstände → Umgebung      (Messuhren)"
echo "  Einstellungen → Geräteliste (Details, Offset, Typ)"
echo
echo "Startet der Dienst nicht, zeigt der Vordergrundlauf den Grund:"
echo "  python3 $DIR/dbus_n2k_tempsense.py --channel $CHANNEL -d"
echo
echo "Deinstallieren:  sh $DIR/uninstall.sh"
