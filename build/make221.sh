set -euo pipefail
. build/player.sh
"$mono" "$compiler" "${refs[@]}" -optimize+ -target:winexe -out:"$1" -win32icon:Kumo.ico "${sources[@]}"
