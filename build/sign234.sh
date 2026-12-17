set -eu
# Run from the Desktop directory. The update tests also use the archived
# 2.1 baseline and the signed 2.2.13, 2.3.0, 2.3.1, 2.3.2 and 2.3.3 manifests as fixtures.
for fixture in build/before22/Kumo.exe build/latest2213.json build/latest230.json build/latest231.json build/latest232.json build/latest233.json; do
    if ! test -s "$fixture"; then
        echo "Missing upgrade fixture: $fixture" >&2
        exit 1
    fi
done
bash build/compile.sh build
bash build/check222.sh
bash build/patch.sh
