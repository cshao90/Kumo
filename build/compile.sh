set -e
export MONO_PATH=$PWD/build/mono/usr/lib/mono/4.5 MONO_CFG_DIR=$PWD/build/mono/etc
compiler=$MONO_PATH/mcs.exe
mono=$PWD/build/mono/usr/bin/mono-sgen
if [ "$1" = test ]; then
 "$mono" "$compiler" -r:System.Web.Extensions -out:build/TimelineTests.exe Timeline.cs tests/TimelineTests.cs
 "$mono" build/TimelineTests.exe
else
 bash build/make221.sh pkg/Kumo.exe
fi
