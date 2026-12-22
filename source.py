"""Create a matching release source ZIP from a clean Git checkout."""
from pathlib import Path, PurePosixPath
import subprocess
import zipfile


def build():
    out = Path("Kumo-2.4.0-source.zip")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], check=True)
    paths = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    listed = {PurePosixPath(p) for p in paths if p}
    for p in listed:
        if p.is_absolute() or ".." in p.parts or Path(p).is_symlink():
            raise ValueError(f"Invalid source entry {p}")
        if p.suffix.lower() in {".key", ".pem", ".pfx", ".kumo", ".exe", ".dll", ".gguf",
                                ".mp4", ".mkv", ".srt", ".bin", ".avi", ".mp3", ".wav"}:
            raise ValueError(f"Unexpected binary or private file {p}")
    for p in Path("build/resources.txt").read_text().splitlines():
        if p and PurePosixPath(p) not in listed:
            raise ValueError(f"Untracked resource {p}")
    subprocess.run(["git", "archive", "--format=zip", "-9", "--output=" + str(out), "HEAD"],
                   check=True)
    with zipfile.ZipFile(out) as archive:
        files = {PurePosixPath(info.filename) for info in archive.infolist() if not info.is_dir()}
        if files != listed or archive.testzip() is not None:
            raise ValueError("Source archive failed inventory or CRC checks")
        print(out, len(files), "source files", out.stat().st_size, "bytes")


if __name__ == "__main__":
    build()
