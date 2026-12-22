"""Pinned optional recognition models for Japanese Enhanced.

A trial's verified extra weights can be used without moving personal data.
Only the explicit model-install action can issue network requests.
"""

import os, shutil, time
from common import atomic, write_state

REAZON = "reazon-research/reazonspeech-k2-v2/resolve/291488c8151be24d7da4bf7af26e533fad96e407/"
TURNS = "onnx-community/pyannote-segmentation-3.0/resolve/733a93b6473d019a773298e08cefa686894b1854/"
VERSION = "acoustic-1"
FILES = (
    (
        "turns/onnx/model.onnx",
        TURNS + "onnx/model.onnx",
        5986908,
        "057ee564753071c0b09b5b611648b50ac188d50846bff5f01e9f7bbf1591ea25",
    ),
    (
        "reazon/tokens.txt",
        REAZON + "tokens.txt",
        45754,
        "2c3ac659818a48a0c04010e0593bbc4d7c8a24a054340b01131499c05fd52def",
    ),
    (
        "reazon/decoder-epoch-99-avg-1.int8.onnx",
        REAZON + "decoder-epoch-99-avg-1.int8.onnx",
        2959337,
        "8f0bff94d38797b03b762634ed03211a8e303d06cc4603cdd0cf4199d6eb1485",
    ),
    (
        "reazon/joiner-epoch-99-avg-1.int8.onnx",
        REAZON + "joiner-epoch-99-avg-1.int8.onnx",
        2696970,
        "49cc7ea1d3d35a40a27442db5e89996da64bf0e683a903dce76e99e57a12e4de",
    ),
    (
        "reazon/encoder-epoch-99-avg-1.int8.onnx",
        REAZON + "encoder-epoch-99-avg-1.int8.onnx",
        154670139,
        "2c7bd08a8a99f9ddd0d9e458456577b1f6279214e51426f114f9eced44c54e1d",
    ),
)

HAAS_VERSION = "haas-ja-1.5-1"
HAAS_HOME = "haas/Haas-ja-v1.5-int8"
HAAS = "third-intelligence/Haas-ja-v1.5-ONNX/resolve/c456bae7792f550169e40c6141ce311f112795c7/Haas-ja-v1.5-int8/"
ADAPTIVE = (
    (
        HAAS_HOME + "/config.json",
        HAAS + "config.json",
        829,
        "e3ccbbed7eb0e69088bfe80bf33a5daa1784875af8fda99095614c22bcd5c7b9",
    ),
    (
        HAAS_HOME + "/decoder_joint.onnx",
        HAAS + "decoder_joint.onnx",
        7893705,
        "4b3e45d2570df3050f403e4394738910d6ee91c252701e2c87ff82712adfa871",
    ),
    (
        HAAS_HOME + "/decoder_step.onnx",
        HAAS + "decoder_step.onnx",
        25046229,
        "37b3ee9e7b6b122ec78921d335aac36974c71e1d189db7bc16bc3fc5013581ea",
    ),
    (
        HAAS_HOME + "/encoder.onnx",
        HAAS + "encoder.onnx",
        1046376,
        "b273cdd8d185dfcac1814fde5bf7065af3f0f98fd699ddc6eb796c31fbbd80a1",
    ),
    (
        HAAS_HOME + "/encoder_weights.bin",
        HAAS + "encoder_weights.bin",
        655100928,
        "5bdc29727071800d5164282b04024703d8bda5e4eeae5b8d5db9a57f3fc9072d",
    ),
    (
        HAAS_HOME + "/mel_filterbank.f32",
        HAAS + "mel_filterbank.f32",
        131584,
        "eb5cf9eb93b8038062ebc849b14ec85098abe1c915bc22262be8ad336bcf563a",
    ),
    (
        HAAS_HOME + "/mel_window.f32",
        HAAS + "mel_window.f32",
        1600,
        "6a66c2c694505b41b8987c4885a618e1a32612b43a4935a208a3c9c956b22d02",
    ),
    (
        HAAS_HOME + "/vocab.json",
        HAAS + "vocab.json",
        23661,
        "156c91933e9297a962ace483cf6a82af744e973c68ed6087b9b283ea0ed5c0d0",
    ),
)


def verify(folder, files=FILES):
    from download import verified

    for name, url, size, digest in files:
        path = folder / name
        if not path.is_file() or path.stat().st_size != size or not verified(path, digest):
            raise ValueError("Missing or corrupt file / 请检查或修复复听模型 · " + name)


def install(base, state, local=None, adaptive=False):
    from download import verified, fetch, HOST

    folder = base / "models"
    folder.mkdir(parents=True, exist_ok=True)
    files = FILES + ADAPTIVE if adaptive else FILES
    trial = base.parent / "KumoSubtitleLab" / "models"
    # A base-only offline import may reuse an already installed group.
    # When the import includes any optional weights, validate the supplied
    # files instead of silently accepting an invalid or incomplete set.
    supplied = local is not None and any((local / f[0]).exists() for f in files)
    if not supplied and os.environ.get("KUMO_REUSE_SPEECH") == "1":
        try:
            verify(trial, files)
        except (OSError, ValueError):
            pass  # Repair by installing in KumoData. Never write trial files.
        else:
            return
    full = sum(it[2] for it in files)
    done = 0
    then = 0.0

    def report(n, _, label):
        nonlocal then
        if not label and time.monotonic() - then < 0.3:
            return
        then = time.monotonic()
        write_state(
            state,
            f"Kumo · {(done + n) / 1e6:.1f} / {full / 1e6:.1f} MB",
            progress=round((done + n) / full * 100),
        )

    for name, path, size, digest in files:
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        report(0, size, "check")
        if not verified(target, digest):
            partial = target.with_name(target.name + ".part")
            # An incomplete trial can still save a second download. Never
            # accept an unverified file, and give explicit imports precedence.
            reuse = local is None and (trial / name).is_file() and verified(trial / name, digest)
            if local or reuse:
                source = (local if local else trial) / name
                if not verified(source, digest):
                    raise ValueError("Invalid file / 请检查 " + name)
                if source.resolve() == partial.resolve():
                    raise ValueError("Choose a different import folder")
                shutil.copyfile(source, partial)
                if not verified(partial, digest):
                    raise ValueError("Invalid copy / 复制失败 " + name)
                partial.replace(target)
            else:
                available = shutil.disk_usage(folder).free
                need = size - (partial.stat().st_size if partial.is_file() else 0)
                if need > available:
                    raise OSError("Insufficient disk space / 硬盘空间不足")
                fetch(target, HOST + path, digest, size, report)
        done += size
    verify(folder, files)
    atomic(folder / "acoustic.ready", "\n".join([VERSION] + [f[0] for f in FILES]))
    if adaptive:
        atomic(folder / "haas.ready", "\n".join([HAAS_VERSION] + [f[0] for f in ADAPTIVE]))
