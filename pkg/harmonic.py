"""Secondary ASR view for strongly periodic foreground interference.

Attenuate sustained harmonics in a separate ASR input. No speech synthesis or
demographic classification. Never modify the playback stream.
"""

from __future__ import annotations
import numpy as np
from acoustic import RATE


def spectrum(samples, window, hop):
    pad = len(window) // 2
    framed = np.pad(samples, pad, mode="reflect")
    x = np.lib.stride_tricks.sliding_window_view(framed, len(window))[::hop]
    return np.fft.rfft(x * window, axis=1).astype("complex64")


def synthesize(freq, window, hop, n):
    # Normalised overlap-add. Use columns for contiguous writes.
    width = len(window)
    frames = np.fft.irfft(freq, n=width, axis=1).astype("f") * window
    length = (len(frames) - 1) * hop + width
    y = np.zeros(length, "f")
    norm = np.zeros(length, "f")
    for i in range(0, width, hop):
        col = min(hop, width - i)

        # The last block may be narrower than a hop (e.g. 1024 / 160).
        # Each view has disjoint rows. Never overlap writes within a view.
        def at(x):
            return np.ndarray(
                shape=(len(frames), col),
                buffer=x,
                offset=i * x.itemsize,
                strides=(hop * x.itemsize, x.itemsize),
                dtype=x.dtype,
            )

        at(y)[:] += frames[:, i : i + col]
        at(norm)[:] += window[i : i + col] ** 2
    y /= np.maximum(norm, 1e-8)
    return y[width // 2 : width // 2 + n]


def smooth(x, size):
    p = size // 2
    return np.lib.stride_tricks.sliding_window_view(np.pad(x, (p, p), mode="edge"), size).mean(-1)


def pitch_track(sig):
    # A short autocorrelation estimate plus continuity across nearby frames.
    width = 800
    signal = np.pad(sig, width // 2, mode="reflect")
    x = np.lib.stride_tricks.sliding_window_view(signal, width)[::160]
    window = np.hanning(width)
    f = np.fft.rfft((x - x.mean(axis=-1, keepdims=True)) * window, n=1600, axis=1)
    power = np.abs(f) ** 2
    power[:, :6] = 0
    power[:, 360:] = 0
    acf = np.fft.irfft(power, n=1600, axis=1)[:, :232]
    acf /= np.maximum(acf[:, 0:1], 1e-8)
    # A period and its multiples can have almost the same autocorrelation.
    # Discount longer lags slightly instead of forcing a pitch range.
    lag = np.arange(24, 222)
    v = acf[:, lag]
    local = (v > acf[:, lag - 1]) & (v >= acf[:, lag + 1])
    strength = np.where(local, v * np.exp(-0.00068 * lag), 0.0)
    best = strength.argmax(axis=1)
    row = np.arange(len(x))
    peak = lag[best]
    v0, v1, v2 = acf[row, peak - 1], acf[row, peak], acf[row, peak + 1]
    delta = (v2 - v0) / np.maximum(1.0e-6, 2 * (2 * v1 - v0 - v2))
    fundamental = RATE / (peak + delta.clip(-0.5, 0.5))
    active = (strength.max(axis=1) > 0.26).astype("f")
    neighbour = np.pad(fundamental, 5, mode="edge")
    neighbour = np.lib.stride_tricks.sliding_window_view(neighbour, 11)
    consistent = np.abs(np.log(fundamental[:, None] / neighbour)) < 0.10
    probable = ((consistent.sum(axis=1) - 3) / 5).clip(0, 1) * active
    return fundamental, v1, probable


def suppress(wave, above=210.0, below=650.0, depth=0.97):
    if len(wave) < 1024:
        return wave.copy()
    wave = np.array(wave, dtype="f")
    f0, score, continuous = pitch_track(wave)
    weight = continuous * ((score - 0.25) / 0.4).clip(0.0, 1.0) * (f0 >= above) * (f0 < below)
    weight = np.minimum(1.0, 1.25 * smooth(weight, 5))
    window = np.hanning(1025)[:-1].astype("f")
    spec = spectrum(wave, window, 160)
    hz = np.arange(spec.shape[1]) * RATE / 1024
    # A local amplitude estimate suppresses only bins close to the comb.
    # Bins between harmonics retain the original phase.
    for a in range(0, len(spec), 128):
        x = spec[a : a + 128]
        voice = f0[a : a + len(x), None]
        harmonic = (np.rint(hz[None, :] / voice)).clip(min=1.0)
        width = np.minimum(0.26 * voice, 22.0 + hz[None, :] * 0.018)
        distance = (hz[None, :] - harmonic * voice) / width
        notch = np.exp(-0.5 * distance**2)
        x *= 1.0 - depth * weight[a : a + len(x), None] * notch
    return synthesize(spec, window, 160, len(wave))
