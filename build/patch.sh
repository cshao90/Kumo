set -eu
. build/ref.sh
export LD_LIBRARY_PATH=$PWD/build/mono/usr/lib
python updates/sign.py 2.3.7.0 build/latest237.json
"$mono" "$compiler" "${refs[@]}" -optimize+ -platform:x64 -target:winexe -win32icon:Kumo.ico -resource:build/latest237.json,release -out:build/Kumo-2.3.7-Upgrade.exe Ui.cs updates/*.cs
"$mono" "$compiler" "${refs[@]}" -platform:x64 -out:build/UpdateTests237.exe Ui.cs tests/UpdateTests.cs updates/Release.cs updates/UpdateKey.cs
"$mono" build/UpdateTests237.exe
