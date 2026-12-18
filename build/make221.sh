. build/ref.sh
"$mono" "$compiler" "${refs[@]}" -optimize+ -platform:x64 -target:winexe -out:"$1" -win32icon:Kumo.ico Ui.cs StatusText.cs PlayerLocale.cs Timeline.cs Host.cs Caption.cs Worker.cs Panel.cs Storage.cs updates/Release.cs updates/UpdateKey.cs updates/UpdateUI.cs
