set -eu
bash build/compile.sh test
bash build/compile.sh release
python manifest.py
NSISDIR=$PWD/build/nsis/usr/share/nsis build/nsis/usr/bin/makensis -INPUTCHARSET UTF8 -V2 Kumo.nsi
build/7z/usr/lib/7zip/7z t Kumo-2.3.4-Setup-x64.exe |tail -12
sha256sum Kumo-2.3.4-Setup-x64.exe
