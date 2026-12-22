"""Offline Zipformer/RNN-T experiment using the same CPU runtime as Kumo."""

from functools import lru_cache
import numpy as np
from acoustic import session, probabilities, RATE


@lru_cache(1)
def matrix():
    scale = np.linspace(np.log1p(20 / 700), np.log1p(8000 / 700), 82)
    f = np.log1p((np.arange(256) * RATE / 512) / 700)[:, None]
    return np.maximum(0.0, 1.0 - np.abs((f - scale[1:-1]) / (scale[1] - scale[0]))).astype("f")


def features(audio, scale=1.0, snip=False):
    # 80 Kaldi log mel bins. Right padding accounts for half-frame rounding.
    if not snip:
        audio = np.pad(audio, (120, 200), mode="symmetric")
    batch = np.lib.stride_tricks.sliding_window_view(audio, 400)[::160] * np.float32(scale)
    batch -= batch.mean(axis=1, keepdims=True)
    frames = batch.copy()
    frames[:, 1:] -= 0.97 * batch[:, :-1]
    frames[:, 0] *= 0.03
    frames *= (np.hanning(400) ** 0.85).astype("f")
    power = np.abs(np.fft.rfft(frames, 512, axis=1)[:, :-1]) ** 2
    return np.log(np.maximum(np.finfo("f").eps, power.astype("f") @ matrix()))


class Reazon:
    def __init__(self, folder, threads=1):
        self.tokens = [""] * 5224
        for row in (folder / "tokens.txt").read_text("utf-8").splitlines():
            token, i = row.rsplit(None, 1)
            self.tokens[int(i)] = token
        self.enc, self.dec, self.join = [
            session(folder / (k + "-epoch-99-avg-1.int8.onnx"), threads if k == "encoder" else 1)
            for k in ("encoder", "decoder", "joiner")
        ]

    def encode(self, audio, scale=1.0, snip=False):
        x = features(audio, scale=scale, snip=snip)
        args = {"x": x[None], "x_lens": np.array([len(x)], "int64")}
        y, length = self.enc.run(None, args)
        return y[0, : int(length[0])]

    def greedy(self, enc, initial=(-1, 0), shift=0.0):
        last = list(initial)

        def project():
            return self.dec.run(None, {"y": np.array([last[-2:]], "int64")})[0]

        pred = project()
        result = []
        for i, s in enumerate(enc):
            logits = self.join.run(None, {"encoder_out": s[None, :], "decoder_out": pred})[0][0]
            x = int(logits.argmax())
            if 0 < x < 5222:
                result.append(
                    (round(shift + i * 0.04, 3), self.tokens[x], round(float(probabilities(logits)[x]), 4))
                )
                last.append(x)
                pred = project()
        return result

    def decode(self, audio, origin, check=lambda: None):
        if len(audio) < 0.18 * RATE:
            return []
        check()
        pad = int(0.9 * RATE)
        v = np.pad(audio, (pad, pad))
        return self.greedy(self.encode(v), shift=origin - 0.9)
