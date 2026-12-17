set -eu
. build/ref.sh
"$mono" "$compiler" "${refs[@]}" -main:CacheTests -out:build/CacheTests.exe tests/CacheTests.cs Timeline.cs Host.cs Caption.cs Worker.cs Panel.cs Storage.cs updates/Release.cs updates/UpdateKey.cs updates/UpdateUI.cs
"$mono" build/CacheTests.exe
bash build/compile.sh test
"${PYTHON:-python}" -B -m unittest discover tests -p 'test_*.py'
