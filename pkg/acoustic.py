"""Local, bounded acoustic observations for Japanese subtitle generation.

All times are seconds on the media clock. Speaker indices are local to a
single analysis window. They are deliberately never exposed as identities.
"""

from dataclasses import dataclass
from functools import cached_property
from itertools import permutations
from math import ceil

RATE = 16000
HOP = 270
RF = 991
SIZE = 10 * RATE


def session(path, threads=1):
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, min(threads, 2))
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def probabilities(logits):
    import numpy as np

    vals = np.exp(logits - logits.max(axis=-1, keepdims=True))
    return vals / vals.sum(axis=-1, keepdims=True)


@dataclass(frozen=True)
class Turn:
    start: float
    end: float
    channel: int
    confidence: float
    overlap: float


@dataclass(frozen=True)
class SpeechMap:
    origin: float
    end: float
    step: float
    # Frame centres at origin + (i + .5) * step.
    # Columns: voice activity, overlap, anonymous local speakers A, B, C.
    values: object

    def frames(self, start, end):
        i = max(0, round((start - self.origin) / self.step))
        j = max(0, round((end - self.origin) / self.step))
        return self.values[i:j]

    def stats(self, start, end):
        block = self.frames(start, end)
        if not len(block):
            return 0.0, 0.0, -1, 0.0
        mean = block.mean(axis=0)
        idx = int(mean[2:].argmax())
        return float(mean[0]), float(mean[1]), idx, float(mean[2 + idx])

    def stable_voice(self, a, b):
        """For extending a cue, reject even a brief well-supported other voice.

        This is stricter than claiming an actual turn in the subtitle. Ignore
        a single model frame and low-confidence label flips around silence.
        """
        import numpy as np

        data = self.frames(a, b)
        if not len(data):
            return False
        active = data[(data[:, 0] >= 0.68) & (data[:, 1] <= 0.25), 2:]
        if not len(active):
            return False
        strong = active >= 0.73
        counts = np.sum(strong, axis=0)
        return np.count_nonzero(counts * self.step >= 0.04) == 1

    def switch(self, t, radius=0.32):
        left = self.stats(t - radius, t - 0.035)
        right = self.stats(t + 0.035, t + radius)
        return left[2] != right[2] and min(left[3], right[3]) >= 0.58 and max(left[1], right[1]) < 0.35

    def runs(self, threshold=0.52, gap=0.14, minimum=0.16, channel=None):
        """Activity, channel or overlap runs with short within-word holes joined."""
        import numpy as np

        if not len(self.values):
            return []
        col = 0 if channel is None else 1 if channel == -1 else channel + 2
        active = self.values[:, col] >= threshold
        edges = np.flatnonzero(np.diff(np.r_[False, active, False])).reshape(-1, 2)
        merged = []
        for a, b in edges:
            if merged and (a - merged[-1][1]) * self.step <= gap:
                merged[-1][1] = int(b)
            else:
                merged.append([int(a), int(b)])
        out = []
        for a, b in merged:
            if (b - a) * self.step < minimum:
                continue
            left = self.origin + a * self.step
            right = min(self.end, self.origin + b * self.step)
            if right - left < minimum:
                continue
            _, overlap, idx, _ = self.stats(left, right)
            out.append(
                Turn(
                    left,
                    right,
                    idx if channel is None else channel,
                    float(self.values[a:b, col].mean()),
                    overlap,
                )
            )
        return out

    def changes(self, lo, hi):
        return [x for x in self.turn_times if lo < x < hi]

    @cached_property
    def turn_times(self):
        import numpy as np

        if len(self.values) < 2:
            return []
        labels = self.values[:, 2:].argmax(axis=1)
        times = self.origin + (np.flatnonzero(labels[1:] != labels[:-1]) + 1) * self.step
        # A direct hand-off and an answer after a pause are different
        # cases. A fixed window centred in a pause mostly measures silence.
        # Examine the voiced shoulders instead. Do not infer an identity
        # across a long silence or a new scene.
        candidates = []
        for t in times:
            if not self.switch(t):
                continue
            if not candidates or t - candidates[-1] > 0.14:
                candidates.append(float(t))
        turns = self.runs(gap=0.075, minimum=0.11)
        for previous, nxt in zip(turns, turns[1:]):
            a, b = previous.end, nxt.start
            t = (a + b) / 2
            if not 0.08 <= b - a <= 0.75:
                continue
            if min(a - previous.start, nxt.end - b) < 0.18:
                continue
            if any(a - 0.13 < x < b + 0.13 for x in candidates):
                continue
            left = self.stats(max(a - 0.36, previous.start), a)
            right = self.stats(b, min(b + 0.36, nxt.end))
            if left[2] != right[2] and min(left[3], right[3]) >= 0.68 and max(left[1], right[1]) <= 0.18:
                candidates.append(float(t))
        return sorted(candidates)


def combine_tiles(tiles, origin, duration):
    """Align speaker permutations only over adjacent, shared sound.

    Merge *probabilities* with a tapered window. Do not confuse competing
    single-speaker hypotheses with actual simultaneous speech. Joint speech
    is an explicit class in the model's seven-state output.
    """
    import numpy as np

    step = 0.01
    n = max(0, ceil(duration / step))
    clock = (np.arange(n) + 0.5) * step
    result = np.zeros((n, 5), "f")
    total = np.zeros(n, "f")
    pairs = np.array([[1, 1, 0], [1, 0, 1], [0, 1, 1]], "f")
    for t, p in tiles:
        if p.ndim != 2 or p.shape[1] != 7 or not len(p) or not np.isfinite(p).all():
            raise ValueError("Invalid local activity model output")
        timeline = t + (np.arange(len(p)) * HOP + (RF - 1) * 0.5) / RATE
        # Use only the real span of the window, never padded audio.
        idx = (clock >= t) & (clock < t + 10.0)
        if not idx.any():
            continue
        grid = clock[idx]
        w = np.minimum(np.minimum(grid - t, t + 10.0 - grid) / 1.25, 1.0).clip(0.035, 1.0).astype("f")
        values = np.column_stack((1.0 - p[:, 0], p[:, 4:].sum(axis=1), p[:, 1:4] + p[:, 4:] @ pairs))
        local = np.stack([np.interp(grid, timeline, c) for c in values.T], axis=1).astype("f")
        shared = total[idx]
        if shared.max() > 0.05:
            prev = result[idx, 2:] / np.maximum(shared[:, None], 1e-6)
            weights = np.minimum(shared, w)
            cos = (prev * weights[:, None]).T @ local[:, 2:]
            order = max(permutations(range(3)), key=lambda q: sum(cos[i, k] for i, k in enumerate(q)))
            local[:, 2:] = local[:, [k + 2 for k in order]]
        result[idx] += local * w[:, None]
        total[idx] += w
    result /= np.maximum(total[:, None], 1e-6)
    # 90 ms smoothing. Normalize at start/end instead of introducing silence.
    if n >= 9:
        pad = np.pad(result, ((4, 4), (0, 0)), mode="edge")
        result = np.lib.stride_tricks.sliding_window_view(pad, 9, axis=0).mean(axis=-1)
    return SpeechMap(origin, origin + duration, step, result)


class TurnModel:
    def __init__(self, path, threads=1):
        self.model = session(path, threads)
        self.name = self.model.get_inputs()[0].name

    def map(self, samples, origin=0.0, check=lambda: None):
        import numpy as np

        length = len(samples)
        if not length:
            return combine_tiles([], origin, 0)

        def tiles():
            last = max(0, length - SIZE)
            offsets = list(range(0, last + 1, SIZE // 2))
            if offsets[-1] != last:
                if len(offsets) > 1 and last - offsets[-1] < RATE:
                    offsets[-1] = last
                else:
                    offsets.append(last)
            for a in offsets:
                check()
                v = np.asarray(samples[a : a + SIZE], dtype="f")
                if len(v) < SIZE:
                    v = np.pad(v, (0, SIZE - len(v)))
                raw = self.model.run(None, {self.name: v[None, None, :]})[0][0]
                yield a / RATE, probabilities(raw)

        return combine_tiles(tiles(), origin, length / RATE)
