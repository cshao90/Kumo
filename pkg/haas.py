"""Local ASR experiment, Japanese offline TDT with time-stamped evidence.

Uses the Haas-ASR 1.5 ONNX interface by Third Intelligence, Apache-2.0.
See https://github.com/third-intelligence/Haas-ASR/tree/main/ondevice/onnx
and the accompanying license for the input, TDT and vocabulary conventions.
"""

from __future__ import annotations
import json, re
import numpy as np
from acoustic import RATE, session, probabilities


def logmel(signal, window, basis):
    # The offline encoder expects 128 bins normalized within this recording.
    if len(signal) < 320:
        raise ValueError("Insufficient audio")
    x = np.asarray(signal, dtype="f").reshape(-1)
    emphasized = x.copy()
    emphasized[1:] -= 0.97 * x[:-1]
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(emphasized, 256), 512)
    frames = frames[: len(x) // 160 * 160 : 160]
    values = np.fft.rfft(frames * window, axis=1)
    spectrum = values.real.astype("f") ** 2 + values.imag.astype("f") ** 2
    power = np.log(basis @ spectrum.T + np.float32(2**-24)).astype("d")
    return ((power - power.mean(1, keepdims=True)) / (1e-5 + power.std(1, ddof=1, keepdims=True))).astype(
        "f"
    )


def pieces(stream):
    pending = []
    for t, token, p in stream:
        m = re.fullmatch("<0x([0-9A-Fa-f]{2})>", token)
        if m:
            pending.append((t, int(m[1], 16), p))
            if len(pending) > 4:
                pending = []
            elif pending:
                try:
                    output = bytes(x[1] for x in pending).decode("utf8")
                except UnicodeDecodeError:
                    continue
                yield pending[0][0], output, min(x[2] for x in pending)
                pending = []
            continue
        pending = []
        if not token.startswith("<") and (value := token.replace("▁", " ").strip()):
            yield t, value, p


class Haas:
    def __init__(self, folder, threads=1):
        self.window = np.pad(np.fromfile(folder / "mel_window.f32", "<f4"), 56)
        self.basis = np.fromfile(folder / "mel_filterbank.f32", "<f4").reshape(128, 257)
        self.words = json.loads((folder / "vocab.json").read_bytes())
        cfg = json.loads((folder / "config.json").read_bytes())
        if len(self.words) != 3072 or cfg["model"] != "Haas-ja-v1.5" or cfg["sample_rate"] != RATE:
            raise ValueError("Incompatible Japanese speech model")
        self.encoder = session(folder / "encoder.onnx", threads)
        self.next = session(folder / "decoder_step.onnx", 1)
        self.hold = session(folder / "decoder_joint.onnx", 1)

    def encode(self, audio):
        features = logmel(audio, self.window, self.basis)
        # Unconditional recognition only. Never build a persistent speaker
        # profile or require enrolment from the viewer.
        inputs = dict(
            mel=features[None], speaker_weight=np.zeros(1, "f"), speaker_embedding=np.zeros((1, 192), "f")
        )
        h, n = self.encoder.run(None, inputs)
        return np.ascontiguousarray(h[0, : int(n[0])], dtype="f")

    def path(self, frames, start, check, style=0):
        blank = len(self.words)
        next_id = blank
        proj = None  # Produced by the first decoder step, then reused on blank jumps.
        memory = np.zeros((1, 48640), "f")
        mode = np.asarray([style], "int32")
        i = extra = 0
        step = 0
        while i < len(frames):
            step += 1
            if not step % 16:
                check()
            x = frames[i : i + 1]
            if next_id is None:
                label, dt, logits = self.hold.run(None, dict(encoded_projected=x, decoder_projected=proj))
            else:
                args = dict(
                    label=np.asarray([next_id], "int32"),
                    mode=mode,
                    decoder_state=memory,
                    encoded_projected=x,
                )
                proj, memory, label, dt, logits = self.next.run(None, args)
            label = int(label[0])
            jump = int(dt[0])
            if label == blank:
                jump = max(jump, 1)
                next_id = None
            else:
                certainty = float(probabilities(logits[0])[label])
                yield round(start + i * 0.08, 3), self.words[label], round(certainty, 4)
                next_id = label
                extra += 1
                if extra >= 10:
                    jump = max(jump, 1)
            i += jump
            if jump:
                extra = 0

    def decode(self, audio, start, check=lambda: None, style=0):
        if len(audio) < 0.20 * RATE:
            return []
        check()
        frames = self.encode(audio)
        check()
        return list(pieces(self.path(frames, start, check, style)))
