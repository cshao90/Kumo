set -eu
. build/ref.sh
export LD_LIBRARY_PATH=$PWD/build/mono/usr/lib
python updates/sign.py 2.3.4.0 build/latest234.json
"$mono" "$compiler" "${refs[@]}" -optimize+ -platform:x64 -target:winexe -win32icon:Kumo.ico -resource:build/latest234.json,release -out:build/Kumo-2.3.4-Upgrade.exe updates/*.cs
"$mono" "$compiler" "${refs[@]}" -platform:x64 -out:build/UpdateTests234.exe tests/UpdateTests.cs updates/Release.cs updates/UpdateKey.cs
"$mono" build/UpdateTests234.exe
