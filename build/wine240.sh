set -eu
. build/wine-env
unset TMPDIR
# Never point this at an actual user's prefix. gui240.py replaces its test
# installation, resets test preferences and creates empty test model files.
export DISPLAY=:125 WINEPREFIX=$WROOT/test240 WINEDLLOVERRIDES='mshtml=' WINEDEBUG=-all
app="$WINEPREFIX/drive_c/users/agent/AppData/Local/Programs/Kumo"
test -f "$app/../../kumo-test-240.txt" || { echo "Missing disposable prefix marker" >&2; exit 1; }
for fixture in "$WINESERVER" "$WINELOADER" "$WROOT/usr/bin/Xvfb" "$app/engine/mpc-hc64.exe" "$app/py/pythonw.exe" \
               build/before22/Kumo.exe build/previous2213/Kumo.exe build/clock.avi build/Kumo-2.3.0-Upgrade.exe build/Kumo-2.3.1-Upgrade.exe build/Kumo-2.3.2-Upgrade.exe build/Kumo-2.3.3-Upgrade.exe build/Kumo-2.3.4-Upgrade.exe build/Kumo-2.3.5-Upgrade.exe build/Kumo-2.3.6-Upgrade.exe build/Kumo-2.3.7-Upgrade.exe build/Kumo-2.3.8-Upgrade.exe build/Kumo-2.4.0-Upgrade.exe build/latest240.json; do
    if ! test -s "$fixture"; then
        echo "Missing Wine test dependency: $fixture" >&2
        exit 1
    fi
done
"$WINESERVER" -k || true
"$WROOT/usr/bin/Xvfb" "$DISPLAY" -nolisten tcp -screen 0 1280x800x24 >build/display240.log 2>&1 &
screenpid=$!
trap '"$WINESERVER" -k 2>/dev/null || true; kill "$screenpid" 2>/dev/null || true' EXIT
sleep 1
kill -0 "$screenpid"
if test -d "$app/targets.json"; then rmdir "$app/targets.json"; fi
if test -f "$app/targets.hold"; then mv "$app/targets.hold" "$app/targets.json"; fi
export KUMO_WINE_TEST=240
timeout 1200 "$WINELOADER" pkg/py/python.exe -I -B -X utf8 build/gui240.py
