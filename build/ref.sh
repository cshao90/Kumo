set -e
export MONO_PATH=$PWD/build/mono/usr/lib/mono/4.5 MONO_CFG_DIR=$PWD/build/mono/etc
compiler=$MONO_PATH/mcs.exe
mono=$PWD/build/mono/usr/bin/mono-sgen
refs=(-nostdlib -noconfig)
for x in mscorlib System System.Core System.Drawing System.Windows.Forms System.Web.Extensions System.Xml System.Configuration System.Security System.Web;do refs+=("-r:build/ref48/$x.dll");done
