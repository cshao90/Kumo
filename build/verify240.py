"""Compare the complete 2.4.0 installer with the clean staging directory.

Run after make.sh. Set SEVENZIP to the path to a 7-Zip executable when
the bundled cross-build path is unavailable. This never runs the installer.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def files_in(root):
    for file in root.rglob("*"):
        if file.is_symlink():
            raise RuntimeError(f"Unexpected symlink in payload at {file}")
        if file.is_file():
            yield file.relative_to(root), file


def verify():
    bundle = Path("Kumo-2.4.0-Setup-x64.exe")
    seven = os.environ.get("SEVENZIP", "build/7z/usr/lib/7zip/7z")
    expected = {p: src for p, src in files_in(Path("pkg"))
                if "__pycache__" not in p.parts and p.suffix not in (".pyc", ".whl")}
    for item in expected:
        # The Python certifi wheel includes a public CA trust bundle.
        if item.as_posix() == "py/Lib/site-packages/certifi/cacert.pem" and (
                digest(expected[item]) == "bb92c6ac31c92f4f553bffd6bf093db02c858c23e111b0b4df9bafa3fdbe00d1"):
            continue
        if (item.name.lower() in {"default.mpcpl", "terms.txt", "history.ini", "mpc-hc64.ini"}
                or item.name.lower().endswith((".history.ini", ".pem", ".key", ".srt",
                                              ".gguf", ".mkv", ".avi", ".mp4", ".asr", ".log"))):
            raise RuntimeError(f"Unexpected file in staging at {item}")
    expected[Path("engine/mpc-hc64.ini")] = Path("mpc-hc64.ini")
    expected[Path("$PLUGINSDIR/vc_redist.x64.exe")] = Path("build/vc_redist.x64.exe")
    helpers = {Path("$PLUGINSDIR") / f for f in
               ("System.dll", "nsDialogs.dll", "LangDLL.dll", "modern-wizard.bmp")}
    with tempfile.TemporaryDirectory() as directory:
        subprocess.run([seven, "x", "-o" + directory, "-y", str(bundle)],
                       check=True, stdout=subprocess.DEVNULL)
        actual = dict(files_in(Path(directory)))
        unexpected = sorted(actual.keys() - expected.keys() - helpers)
        mismatch = [p for p, source in expected.items()
                    if p not in actual or digest(source) != digest(actual[p])]
        if unexpected or mismatch:
            raise RuntimeError(f"Unexpected files {unexpected[:5]}, mismatches {mismatch[:5]}")
        print("PASS verified", len(expected), "payload files with SHA-256")
        print("NSIS helpers", sorted(str(p) for p in actual.keys() & helpers))
        print(bundle.name, bundle.stat().st_size, "bytes", digest(bundle))


if __name__ == "__main__":
    verify()
