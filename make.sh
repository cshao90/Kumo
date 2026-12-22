set -euo pipefail
bash build/compile.sh test
bash build/compile.sh release
cp COPYING.txt pkg/
mkdir -p pkg/licenses
cp licenses/* pkg/licenses/
python manifest.py
NSISDIR=$PWD/build/nsis/usr/share/nsis build/nsis/usr/bin/makensis -INPUTCHARSET UTF8 -V2 Kumo.nsi
build/7z/usr/lib/7zip/7z t Kumo-2.4.0-Setup-x64.exe |tail -12
sha256sum Kumo-2.4.0-Setup-x64.exe
