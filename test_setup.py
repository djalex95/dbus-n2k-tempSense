#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests von setup: Installation, Venus-OS-Update, Deinstallation.

    python3 test_setup.py

Braucht nur bash (unter Windows das von Git). Jeder Ablauf bekommt ein
eigenes Wegwerfverzeichnis; /data, /service, /opt/victronenergy, /etc/venus
und /var/log zeigen dort hinein. Befehle wie svc, pgrep und sleep sind
Attrappen, die Uhr laeuft nur, wenn jemand sleep aufruft.

SetupHelper wird durch eine kleine Attrappe ersetzt. Gegen das echte
SetupHelper (Ordner mit HelperResources) laeuft der Test mit

    SETUPHELPER_DIR=/pfad/zu/SetupHelper python3 test_setup.py

Hintergrund: PackageManager uebergeht Pakete mit "-temp" im Namen. Bis 1.3
war dbus-n2k-tempSense deshalb nach jedem Venus-OS-Update weg.
"""

import concurrent.futures
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = "dbus-n2k-tempSense"
SETUP = os.environ.get("SETUP_FILE") or os.path.join(HERE, "setup")
REAL_HELPER = os.environ.get("SETUPHELPER_DIR")
HOOK = "# >>> %s >>>" % PKG

PATHS = re.compile(r"(?<![\w$}\])*])/(data|etc/venus|opt/victronenergy|service"
                   r"|var/log)(?![\w-])")


def find_bash():
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("LOCALAPPDATA", "") + r"\Programs"):
            exe = os.path.join(base, "Git", "bin", "bash.exe")
            if os.path.exists(exe):
                return exe
    return shutil.which("bash")


BASH = find_bash()

HELPER = r'''
pkgDir="$( cd "$(dirname $0)" >/dev/null 2>&1 ; /bin/pwd -P )"
packageName=$(basename "$pkgDir")
scriptAction=NONE
for a in "$@"; do
    case "$a" in install) scriptAction=INSTALL ;; uninstall) scriptAction=UNINSTALL ;; esac
done
endScript ()
{
    local o=/data/setupOptions/$packageName s
    for s in $(ls "$pkgDir/services"); do
        rm -rf "/opt/victronenergy/service/$s"
        if [ $scriptAction == INSTALL ]; then
            cp -R "$pkgDir/services/$s" "/opt/victronenergy/service/$s"
            [ -e "/service/$s" ] || cp -R "$pkgDir/services/$s" "/service/$s"
        else
            rm -rf "/service/$s"
        fi
    done
    if [ $scriptAction == INSTALL ]; then
        rm -f "$o/DO_NOT_AUTO_INSTALL"
        cp "$pkgDir/version" "/etc/venus/installedVersion-$packageName"
    else
        touch "$o/DO_NOT_AUTO_INSTALL"
        rm -f "/etc/venus/installedVersion-$packageName"
    fi
    exit 0
}
'''

# sleep dreht die gestellte Uhr weiter und laesst das Drehbuch laufen
STUBS = {
    "sleep": 't=$(cat "$R/clock"); t=$((t + ${1%%.*})); echo $t > "$R/clock"\n'
             '[ -f "$R/story" ] && . "$R/story"\nexit 0\n',
    "pgrep": 'case "$*" in *svscan*) exit 0 ;; esac\n[ -f "$R/pmbusy" ]\n',
    "setsid": 'echo x > "$R/bg.started"\n"$@"\necho $? > "$R/bg.done"\n',
    "ip": 'cat "$R/clock" >> "$R/installs"\n'
          'echo "can8             UP             <NOARP,UP,LOWER_UP,ECHO>"\n',
    "svstat": 'echo "$1: up (pid 1) 5 seconds"\n',
    "mount": 'echo "/dev/root on / type ext4 (rw,noatime)"\n',
    "df": 'echo Filesystem\necho "/dev/root 20000 1000 17000 7% /"\n',
    "tai64n": "cat\n",
    "svc": "exit 0\n",
    "kill": "exit 0\n",
    "reboot": 'echo x > "$R/rebooted"\n',
}


class GX(object):
    """Ein GX-Geraet im Wegwerfverzeichnis."""

    def __init__(self, helper=True):
        self.dir = tempfile.mkdtemp(prefix="setuptest")
        self.root = self.dir.replace("\\", "/")
        if re.match(r"[A-Za-z]:", self.root):
            self.root = "/" + self.root[0].lower() + self.root[2:]
        self.write("clock", "0\n")
        for name, body in STUBS.items():
            self.write("bin/" + name, "#!/bin/bash\n" + body)
        for d in ("service", "opt/victronenergy/service", "var/log",
                  "data/setupOptions", "etc/venus/installedModifications"):
            os.makedirs(self.path(d), exist_ok=True)
        self.write("etc/venus/machine", "raspberrypi2\n")
        self.write("opt/victronenergy/version", "v3.85\nVictron Energy\n1\n")
        self.add_package()
        if helper:
            self.add_helper()

    def path(self, rel):
        return os.path.join(self.dir, *rel.split("/"))

    def exists(self, rel):
        return os.path.exists(self.path(rel))

    def read(self, rel):
        with open(self.path(rel), encoding="utf-8", newline="") as f:
            return f.read()

    def write(self, rel, text):
        os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
        with open(self.path(rel), "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(self.path(rel), 0o755)

    def remove(self, rel):
        if self.exists(rel):
            os.remove(self.path(rel))

    def remap(self, text):
        return PATHS.sub(lambda m: "%s/%s" % (self.root, m.group(1)), text)

    def copy(self, src, rel):
        with open(src, encoding="utf-8", newline="") as f:
            self.write(rel, self.remap(f.read()))

    def add_package(self):
        base = "data/%s/" % PKG
        self.copy(SETUP, base + "setup")
        for name in ("packageHooks", "config.default", "version",
                     "services/%s/run" % PKG, "services/%s/log/run" % PKG):
            self.copy(os.path.join(HERE, *name.split("/")), base + name)

    def add_helper(self):
        base = "data/SetupHelper/HelperResources/"
        if REAL_HELPER:
            src = os.path.join(REAL_HELPER, "HelperResources")
            for name in os.listdir(src):
                self.copy(os.path.join(src, name), base + name)
            # liegt SetupHelper als Programm fuer den GX bei; hier wird
            # nichts gepatcht, es muss sich nur starten lassen
            self.write("data/SetupHelper/patch", "#!/bin/bash\nexit 0\n")
        else:
            self.write(base + "IncludeHelpers", self.remap(HELPER))

    def bash(self, command):
        env = dict(os.environ, R=self.root)
        p = subprocess.run(
            [BASH, "-c", 'export PATH="$R/bin:/usr/bin:/bin"; ' + command],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=120)
        return p.returncode, p.stdout.decode("utf-8", "replace")

    def setup(self, args):
        return self.bash('"$R/data/%s/setup" %s' % (PKG, args))

    def boot(self):
        """rc.local laufen lassen und auf den Hintergrundteil warten."""
        for name in ("bg.started", "bg.done"):
            self.remove(name)
        self.write("clock", "0\n")
        # /service ist ein RAM-Laufwerk und wird beim Start gefuellt
        shutil.rmtree(self.path("service"))
        shutil.copytree(self.path("opt/victronenergy/service"),
                        self.path("service"))
        rc = 0
        if self.exists("data/rc.local"):
            rc, _ = self.bash('sh "$R/data/rc.local"')
        end = time.time() + 3
        while time.time() < end and not self.exists("bg.started"):
            time.sleep(0.05)
        end = time.time() + 100
        while self.exists("bg.started") and not self.exists("bg.done"):
            if time.time() > end:
                raise RuntimeError("Hintergrundteil haengt")
            time.sleep(0.05)
        return rc

    def venus_update(self, flag=True):
        """Neues Root-Dateisystem: alles ausserhalb von /data ist weg."""
        shutil.rmtree(self.path("opt/victronenergy/service"))
        shutil.rmtree(self.path("etc/venus"))
        os.makedirs(self.path("opt/victronenergy/service"))
        os.makedirs(self.path("etc/venus/installedModifications"))
        self.write("etc/venus/machine", "raspberrypi2\n")
        self.write("opt/victronenergy/version", "v3.87\nVictron Energy\n2\n")
        self.remove("installs")
        if flag:
            self.write("etc/venus/REINSTALL_PACKAGES", "")

    @property
    def installed(self):
        return (self.exists("etc/venus/installedVersion-" + PKG)
                and self.exists("service/%s/run" % PKG)
                and self.exists("opt/victronenergy/service/%s/run" % PKG))

    def install_times(self):
        """Uhrzeiten, zu denen postInstall lief."""
        if not self.exists("installs"):
            return []
        return sorted({int(x) for x in self.read("installs").split()})


# --------------------------------------------------------------------------
# Ablaeufe. Jeder liefert eine Liste (ok, Text).
# --------------------------------------------------------------------------
PM_DONE = 'if [ $t -ge 20 ]; then rm -f "$R/etc/venus/REINSTALL_PACKAGES"; fi\n'


def hooks(gx):
    return gx.read("data/rc.local").count(HOOK) if gx.exists("data/rc.local") else 0


def t_install(gx):
    rc, out = gx.setup("install")
    yield rc == 0 and gx.installed, "Installation: " + out[-200:]
    yield hooks(gx) == 1, "Boot-Eintrag vorhanden"
    first = gx.read("data/rc.local")
    gx.setup("install")
    yield gx.read("data/rc.local") == first, "zweite Installation aendert rc.local nicht"
    yield gx.read("data/rc.local").startswith("#!/bin/sh\n"), "rc.local hat eine Shebang"
    yield gx.boot() == 0, "rc.local laeuft durch"
    yield not gx.exists("bg.started"), "normaler Start: nichts zu tun"


def t_update(gx):
    gx.setup("install")
    cfg = "data/setupOptions/%s/config" % PKG
    gx.write(cfg, "CHANNEL=can8\nADDRESS=77\n")
    gx.venus_update()
    # Flagge faellt bei 20 s, die letzte Installation endet erst bei 75 s
    gx.write("pmbusy", "")
    gx.write("story", PM_DONE + 'if [ $t -ge 75 ]; then rm -f "$R/pmbusy"; fi\n')
    yield not gx.installed, "nach dem Update zunaechst weg"
    gx.boot()
    yield gx.installed, "nach dem Update wieder da"
    yield gx.install_times() and min(gx.install_times()) >= 100, \
        "wartet auf PackageManager: %s" % gx.install_times()
    yield gx.read(cfg) == "CHANNEL=can8\nADDRESS=77\n", "Einstellungen unveraendert"
    yield hooks(gx) == 1, "Boot-Eintrag bleibt fuer das naechste Update"
    yield not gx.exists("rebooted"), "kein eigener Neustart"
    gx.boot()
    yield gx.installed and not gx.exists("bg.started"), "danach normaler Start"


def t_managed(gx):
    # Paket, das PackageManager kennt (z. B. dbus-n2k-dimmer)
    gx.setup("install")
    gx.venus_update()
    gx.write("story", PM_DONE + 'if [ $t -eq 15 ]; then "$R/data/%s/setup" '
             'install runFromPm > /dev/null 2>&1; fi\n' % PKG)
    gx.boot()
    yield gx.installed, "von PackageManager installiert"
    yield gx.install_times() == [15], "nicht doppelt: %s" % gx.install_times()


def t_reboot_while_waiting(gx):
    gx.setup("install")
    gx.venus_update()
    # PackageManager startet nach seiner letzten Installation neu
    gx.write("story", PM_DONE + 'if [ $t -ge 40 ]; then builtin kill -9 $PPID; fi\n')
    gx.boot()
    yield not gx.installed, "vom Neustart unterbrochen"
    gx.write("story", PM_DONE)
    gx.boot()
    yield gx.installed, "beim naechsten Start installiert"


def t_uninstall(gx):
    gx.setup("install")
    rc, out = gx.setup("uninstall")
    yield rc == 0 and not gx.installed, "Deinstallation: " + out[-200:]
    yield hooks(gx) == 0, "Boot-Eintrag entfernt"
    gx.venus_update()
    gx.boot()
    yield not gx.installed, "kommt nach einem Update nicht zurueck"


def t_uninstall_while_waiting(gx):
    gx.setup("install")
    gx.venus_update()
    gx.write("story", PM_DONE + 'if [ $t -eq 30 ]; then touch "$R/data/setupOptions/'
             '%s/DO_NOT_AUTO_INSTALL"; fi\n' % PKG)
    gx.boot()
    yield not gx.installed, "absichtlich entfernt bleibt entfernt"


def t_manager_hangs(gx):
    gx.setup("install")
    gx.venus_update()
    gx.boot()
    yield gx.installed, "haengender PackageManager: trotzdem installiert"
    yield gx.install_times() == [900], "nach 15 min: %s" % gx.install_times()


def t_rc_local(gx):
    old = ("#!/bin/bash\necho a > /dev/null\n\n# >>> %s >>>\n"
           "[ -x /data/%s/setup ] && /data/%s/setup boot > /dev/null 2>&1\n"
           "# <<< %s <<<\nexit 0" % (PKG, PKG, PKG, PKG))
    gx.write("data/rc.local", old)
    gx.setup("install")
    text = gx.read("data/rc.local")
    yield hooks(gx) == 1, "alter Eintrag ersetzt"
    yield text.startswith("#!/bin/bash\n"), "Shebang bleibt"
    yield "echo a > /dev/null" in text and text.rstrip().endswith("exit 0"), \
        "fremde Zeilen bleiben"
    yield text.index(HOOK) < text.index("exit 0"), "Eintrag steht vor exit 0"
    gx.setup("uninstall")
    text = gx.read("data/rc.local")
    yield PKG not in text and "echo a > /dev/null" in text, "sauber entfernt"

    gx.write("data/rc.local", "\n\n\n")
    gx.setup("install")
    yield gx.read("data/rc.local").startswith("#!/bin/sh\n# >>>"), "leere rc.local"

    gx.write("data/rc.local", "echo b > /dev/null\n")
    gx.setup("install")
    text = gx.read("data/rc.local")
    yield text.startswith("#!/bin/sh\n") and "echo b > /dev/null\n" in text \
        and hooks(gx) == 1, "rc.local ohne Shebang"


def t_standalone(gx):
    rc, out = gx.setup("install")
    yield rc == 0 and gx.installed and hooks(gx) == 1, "ohne SetupHelper: " + out[-200:]
    gx.venus_update(flag=False)
    gx.boot()
    yield gx.installed, "ohne SetupHelper nach dem Update wieder da"
    gx.setup("uninstall")
    yield not gx.installed and hooks(gx) == 0, "ohne SetupHelper deinstalliert"


def t_helper_removed(gx):
    gx.setup("install")
    shutil.rmtree(gx.path("data/SetupHelper"))
    gx.venus_update(flag=False)
    gx.boot()
    yield gx.installed, "SetupHelper spaeter entfernt: Update klappt trotzdem"


def t_versions(gx):
    with open(os.path.join(HERE, "version")) as f:
        v = f.read().strip()
    with open(os.path.join(HERE, "dbus_n2k_tempsense.py"), encoding="utf-8") as f:
        m = re.search(r'^VERSION = "([^"]+)"', f.read(), re.M)
    yield v == "v" + m.group(1), "version und VERSION passen zusammen"


def run(test):
    gx = GX(helper=test is not t_standalone)
    try:
        return test.__name__, list(test(gx))
    except Exception as e:
        return test.__name__, [(False, "Ausnahme: %r" % e)]
    finally:
        shutil.rmtree(gx.dir, ignore_errors=True)


def main():
    if not BASH:
        print("bash fehlt")
        return 1
    tests = [v for k, v in globals().items() if k.startswith("t_")]
    checks = fails = 0
    with concurrent.futures.ThreadPoolExecutor(6) as ex:
        for name, result in ex.map(run, tests):
            for ok, text in result:
                checks += 1
                if not ok:
                    fails += 1
                    print("FEHLER %s: %s" % (name, text))
    print("\n%d Pruefungen, %d Fehler%s"
          % (checks, fails, " (echtes SetupHelper)" if REAL_HELPER else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
