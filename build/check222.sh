set -euo pipefail
. build/player.sh
"$mono" "$compiler" "${refs[@]}" -main:PackageTests -out:build/PackageTests.exe tests/PackageTests.cs
"$mono" build/PackageTests.exe pkg/Kumo.exe
for target in CacheTests UiTests StatusTextTests PlayerLocaleTests ListeningTests TimelineTests; do
    main="$target"
    if [[ "$target" = TimelineTests ]];then main=Test;fi
    "$mono" "$compiler" "${refs[@]}" -main:"$main" -out:"build/$target.exe" "tests/$target.cs" "${sources[@]}"
    "$mono" "build/$target.exe"
done
"${PYTHON:-python}" -B -m unittest discover tests -p 'test_*.py'
