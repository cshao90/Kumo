"""Input an authoritative source sentence for an isolated translation control.

For the matching single-sentence recordings prepared by parallel.py only.
Never attach these diagnostic transcripts to a real player's cache.
"""

from pathlib import Path
import argparse
import hashlib
import json
import sys
import wave


def sample(video, version, schema, window, valid):
    source = video.resolve(strict=True)
    entries = json.loads(video.with_suffix(".ref").read_text("utf-8"))
    with wave.open(str(source), "rb") as f:
        duration = f.getnframes() / f.getframerate()
    if len(entries) != 1 or not 0 < duration < window or not valid(entries, [0, duration], "ja", 3):
        raise ValueError("Expected a single sentence in one media window")
    stat = source.stat()
    spec = f"{source}|{stat.st_size}|{stat.st_mtime_ns}|0|ja|duo|{version}"
    key = hashlib.sha256(spec.encode()).hexdigest()[:16]
    data = [entries, "", "", "ja", [0, duration], schema, [], []]
    return key, data


def populate(files, dest, identity):
    if not files or dest.exists() or dest.is_symlink():
        raise ValueError("Expected files and a NEW isolated work directory")
    records = [sample(p, *identity) for p in files]
    if len({key for key, _ in records}) != len(records):
        raise ValueError("Repeated recording")
    dest.mkdir(mode=0o700)
    (dest / "ORACLE_ONLY.txt").write_text(
        "Translation of provided Japanese references only. No speech recognition.\n", "utf-8"
    )
    for key, data in records:
        folder = dest / "Subtitles" / ".cache" / ("speech-" + key)
        folder.mkdir(parents=True, mode=0o700)
        (folder / "0.asr").write_text(json.dumps(data, ensure_ascii=False), "utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("recordings", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve(strict=True) / "pkg"))
    import live, evidence

    version = "|".join([live.JP_TIMING_REVISION, evidence.REVISION, evidence.ADAPTIVE_REVISION])
    files = sorted(args.recordings.glob("*.wav"))
    if len(files) != 24:
        raise SystemExit("Expected the complete 24-sentence parallel corpus")
    populate(files, args.work, (version, live.RECALL, live.SPAN, live.valid_slot))
    print("Isolated translation control ready")
