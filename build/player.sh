# Shared release inputs for the Linux/Mono build and Windows integration tests.
. build/ref.sh
refs+=(-langversion:5 -warn:4 -platform:x64)
sources=(Ui.cs StatusText.cs PlayerLocale.cs Timeline.cs Host.cs Caption.cs Worker.cs Panel.cs Storage.cs
         SpeechOptions.cs Listen.cs Transcript.cs Bundled.cs updates/Release.cs updates/UpdateKey.cs updates/UpdateUI.cs)
while IFS= read -r resource || [[ -n "$resource" ]]; do
    resource="$(printf '%s' "$resource" | tr -d '\r')"
    [[ -z "$resource" ]] && continue
    if [[ ! -f "$resource" || -L "$resource" ]]; then
        echo "Missing or invalid program resource: $resource" >&2
        exit 1
    fi
    refs+=("-resource:$resource,Kumo.$(basename "$resource")")
done < build/resources.txt
