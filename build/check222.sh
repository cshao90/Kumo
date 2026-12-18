set -eu
. build/ref.sh
"$mono" "$compiler" "${refs[@]}" -main:CacheTests -out:build/CacheTests.exe tests/CacheTests.cs Ui.cs StatusText.cs PlayerLocale.cs Timeline.cs Host.cs Caption.cs Worker.cs Panel.cs Storage.cs updates/Release.cs updates/UpdateKey.cs updates/UpdateUI.cs
"$mono" build/CacheTests.exe
"$mono" "$compiler" "${refs[@]}" -main:UiTests -out:build/UiTests.exe tests/UiTests.cs Ui.cs StatusText.cs PlayerLocale.cs Timeline.cs Host.cs Caption.cs Worker.cs Panel.cs Storage.cs updates/Release.cs updates/UpdateKey.cs updates/UpdateUI.cs
"$mono" build/UiTests.exe
for target in StatusText PlayerLocale; do
    "$mono" "$compiler" "${refs[@]}" -main:"${target}Tests" -out:"build/${target}Tests.exe" "$target.cs" "tests/${target}Tests.cs"
    "$mono" "build/${target}Tests.exe"
done
bash build/compile.sh test
"${PYTHON:-python}" -B -m unittest discover tests -p 'test_*.py'
