"""Check the completed exports that a player can reuse, without model calls.

Run each version under a separate process. Rebuild a tiny disposable profile
from its own SRT and review metadata only. Do not change the original output.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def check_rows(left, right):
    """Compare to the nearest millisecond and require identical Unicode."""
    if len(left) != len(right):
        raise ValueError("Cue count changed")
    for (a, b, t), (x, y, s) in zip(left, right, strict=True):
        if not (abs(a - x) <= 0.000501 and abs(b - y) <= 0.000501 and t == s):
            raise ValueError("Text or time changed")


def nested(rows, marks):
    pairs = 0
    for a, b, kind in marks:
        if kind != 8:
            continue
        if not any(
            abs(x - a) < 0.002 and abs(y - b) < 0.002 and lead[0] < x < y < lead[1]
            for lead, (x, y, _) in zip(rows, rows[1:])
        ):
            raise ValueError("Detached secondary reply")
        pairs += 1
    return pairs


def restore(media, work, live, *, experimental, adaptive, channel="zh"):
    result = json.loads((work / (media.stem + "-" + channel + ".json")).read_text("utf8"))
    if not result.get("done") or result.get("error"):
        raise ValueError("Incomplete test")
    rows = result["rows"]
    if not rows:
        return Counter(empty=1)
    if any(live.RAW in line for _, _, line in rows):
        return Counter(retry=1)
    src = Path(result["file"]).resolve(strict=True)
    root = (work / "Subtitles").resolve(strict=True)
    if root.parent != work.resolve() or src.parent != root or src.suffix != ".srt":
        raise ValueError("Unexpected export")
    check_rows(rows, live.saved_rows(src))
    with TemporaryDirectory(prefix="KumoPlayback-") as tmp:
        profile = Path(tmp)
        out = profile / "Subtitles"
        out.mkdir()
        shutil.copy2(src, out / src.name)
        if channel == "zh":
            tag = src.name.rsplit(".", 3)[1]
            if len(tag) != 16 or not all(c in "0123456789abcdef" for c in tag):
                raise ValueError("Unexpected cache key")
            meta = root / ".cache" / tag / "review.meta"
            if meta.resolve(strict=True).parent.parent.parent != root:
                raise ValueError("Unexpected review metadata")
            dest = out / ".cache" / tag
            dest.mkdir(parents=True)
            shutil.copy2(meta, dest / meta.name)
        else:
            # Original-language hints can also be reconstructed from a
            # speech cache. This isolated check only covers the SRT metadata.
            raise ValueError("Test complete translated profiles only")
        status = profile / "probe.json"
        status.with_suffix(".pos").write_text("0 1 0 0 1", "ascii")
        opts = dict(lab_root=profile, adaptive=adaptive) if experimental else {}
        error = AssertionError("An SRT replay requested an AI model")
        with patch.object(live, "load_speech", side_effect=error), patch.object(
            live, "Translator", side_effect=error
        ):
            live.play(
                media.resolve(strict=True), 0, status, "ja", profile, "duo", channel, "fast", "cpu", "sakura",
                review="on", policy="flow", **opts
            )
        reopened = json.loads(status.read_text("utf8"))
        if not reopened.get("done") or reopened.get("error") or reopened.get("parallel"):
            raise ValueError("Did not use saved subtitles")
        check_rows(rows, reopened["rows"])
        marks = reopened.get("listen", [])
        if sorted(result.get("listen", [])) != sorted(marks):
            raise ValueError("Listening markers changed")
        for value in ("review_total", "review_done", "review_fallback"):
            if result.get(value) != reopened.get(value):
                raise ValueError("Review counter changed")
        return Counter(reopened=1, cues=len(rows), marks=len(marks), replies=nested(reopened["rows"], marks))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "work"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    os.umask(0o077)
    sys.path.insert(0, str(args.root.resolve(strict=True) / "pkg"))
    import live

    files = [f for entry in args.files for f in (sorted(entry.glob("*.wav")) if entry.is_dir() else [entry])]
    if not files or len({f.stem for f in files}) != len(files):
        raise ValueError("Supply recordings with unique stems")
    results = Counter(files=len(files))
    for media in files:
        results.update(restore(media, args.work, live, experimental=not args.baseline, adaptive=not args.baseline))
    print(json.dumps(dict(results), sort_keys=True))


if __name__ == "__main__":
    main()
