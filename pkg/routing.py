"""Decide when a lightweight Japanese pass is sufficient for an entire clock interval.

A time match alone never permits a fast pass. Require an independent decoder
reading, voice coverage, complete boundaries and no evidence for cross-talk.
Every refusal sends the original samples to the full recognizer.
"""

from __future__ import annotations
from dataclasses import dataclass
from math import isfinite
import re

from agreement import key, noise, fragile, meaningful, numeric_units, protected_mismatch
from contextual import is_outro, repetition_count


@dataclass(frozen=True)
class Unit:
    time: float
    text: str
    probability: float


@dataclass(frozen=True)
class Phrase:
    row: list
    support: int
    length: int
    safe: bool
    exact: bool


@dataclass(frozen=True)
class Screening:
    phrases: tuple
    fallback: str

    @property
    def accepted(self):
        return bool(self.phrases) and not self.fallback

    @property
    def rows(self):
        return [p.row[:] for p in self.phrases]


def flatten(points):
    return [(c, item.time, k) for k, item in enumerate(points) for c in key(item.text)]


def anchors(source, reference):
    """Ordered time-constrained alignment, keyed by the source character."""
    if not source or not reference or max(len(source), len(reference)) > 420:
        return {}
    m = len(reference)
    prior = [0.0] * (m + 1)
    directions = [None]
    for x, t, _ in source:
        ops = bytearray(m + 1)
        row = [0.0]
        for j, (y, u, _) in enumerate(reference, 1):
            best, op = prior[j], 1
            if row[-1] > best:
                best, op = row[-1], 2
            dt = abs(t - u)
            if x == y and dt <= 0.44 and prior[j - 1] + 1 - dt > best:
                best, op = prior[j - 1] + 1 - dt, 3
            row.append(best)
            ops[j] = op
        prior = row
        directions.append(ops)
    i, j = len(source), len(reference)
    result = {}
    while i and j:
        op = directions[i][j]
        if op == 3:
            result[i - 1] = j - 1
        i -= int(op != 2)
        j -= int(op != 1)
    return result


def clean_edges(points):
    """Keep punctuation with its own line; don't create a punctuation-only line."""
    out = []
    for unit in points:
        if key(unit.text):
            out.append(unit)
        elif out:
            prev = out[-1]
            out[-1] = Unit(prev.time, prev.text + unit.text, prev.probability)
    return out


def groups(units, switches, view):
    """Natural pause, clear punctuation, a turn, or a readable line limit."""
    first = 0
    for i in range(1, len(units)):
        left, right = units[i - 1], units[i]
        gap = right.time - left.time
        size = left.time - units[first].time
        switch = any(left.time - 0.025 < t <= right.time + 0.025 for t in switches)
        pause = gap > 1.15
        if gap > 0.48 and not pause:
            a, b = left.time + 0.10, right.time - 0.08
            pause = view.activity.stats(a, b)[0] < 0.54 and view.voice(a, b) < 0.53 * (b - a)
        if (
            pause
            or switch
            or re.search("[。?!？！]$", left.text)
            or size >= 4.5
            and left.text.endswith("、")
            and i + 2 < len(units)
        ):
            yield first, i
            first = i
    if units:
        yield first, len(units)


def quiet_window(view, lo, hi, rows):
    """Check real gaps, including the beginning and end of the interval."""
    end = lo
    runs = view.activity.runs(0.56, 0.12, 0.28)
    for a, b, *_ in rows + [[hi, hi, ""]]:
        if a - end > 0.34:
            active, _, _, _ = view.activity.stats(end, a)
            if view.voice(end, a, 0.35) > 0.24 and active >= 0.42:
                return False
            for run in runs:
                x, y = max(run.start, end), min(run.end, a)
                if y - x > 0.30 and view.voice(x, y, 0.29) >= 0.19:
                    return False
        end = b
    return True


def longest_hole(flags):
    best = length = 0
    for ok in flags:
        length = 0 if ok else length + 1
        best = max(length, best)
    return best


def eligible(view, lo, hi):
    if hi - lo < 0.55 or view.activity.changes(lo, hi):
        return False
    if view.voice(lo, hi, 0.32) < 0.24 or view.activity.stats(lo, hi)[0] < 0.06:
        return False
    return not any(
        min(run.end, hi) - max(run.start, lo) > 0.23
        for run in view.activity.runs(0.53, 0.07, 0.24, channel=-1)
    )


def preview(result, view, first, now, clean):
    """Only whole, exact utterances. No text across a disputed boundary."""
    from evidence import View, prompt_preview

    if not result or result.fallback in ("turns", "overlap", "clock", "edge", "meaning", "weak"):
        return
    for p in result.phrases:
        a, b, t = p.row
        if b <= now + 0.18:
            continue
        if not p.safe or not p.exact or p.length < 4 or a > now + 4:
            return
        isolated = View(view.activity, view.origin, view.end, view.vad, [])
        isolated.add_sense(*first)
        return prompt_preview([p.row], isolated, now, clean)


def screen(raw, sense, lo, hi, view, clean):
    """Independent Fast TDT and CTC observations. Times are in seconds.

    A TDT emission typically follows a CTC peak by two 80 ms encoder
    steps. Calibrate once, then use aligned CTC peaks for individual words.
    Never modify the player clock or carry an offset across media.
    """

    def reject(reason):
        return Screening((), reason)

    if not raw or not sense or len(sense) != 4:
        return reject("empty")
    if not (isfinite(lo) and isfinite(hi) and 0 <= lo < hi):
        return reject("clock")
    ctc, tags, start, end = sense
    if "<|ja|>" not in tags or "<|Speech|>" not in tags:
        return reject("voice")
    if not (isfinite(start) and isfinite(end) and start <= lo + 0.001 and hi <= end + 0.001):
        return reject("clock")
    for points in (raw, ctc):
        if any(
            not (isfinite(t) and isfinite(p) and 0 <= p <= 1 and t >= 0 and isinstance(s, str))
            for t, s, p in points
        ):
            return reject("confidence")
    # Compare original numeric punctuation and roles before flattening.
    conflict = protected_mismatch("".join(s for _, s, _ in raw),
                                  "".join(s for t, s, _ in ctc if lo <= start + t < hi))
    voiced = clean_edges([Unit(max(lo, lo + t - 0.16), s, p) for t, s, p in numeric_units(raw)])
    reference = [Unit(start + t, s, p) for t, s, p in ctc if lo <= t + start < hi and key(s)]
    if not voiced or not reference:
        return reject("no_evidence")
    if (
        voiced[-1].time >= hi
        or any(x.time > y.time for x, y in zip(voiced, voiced[1:]))
        or any(x.time > y.time for x, y in zip(reference, reference[1:]))
    ):
        return reject("clock")
    left, right = flatten(voiced), flatten(reference)
    if not left or not right:
        return reject("empty")
    hits = anchors(left, right)
    if not hits:
        return reject("no_match")
    points = {}
    for i, j in hits.items():
        points.setdefault(left[i][2], []).append(right[j][1])
    projected = []
    for i, unit in enumerate(voiced):
        t = unit.time
        matches = points.get(i)
        if matches:
            t += 0.75 * (min(matches) - t)
        projected.append(Unit(max(projected[-1].time if projected else lo, t), unit.text, unit.probability))
    voiced = projected
    turns = view.activity.changes(lo, hi)
    runs = view.activity.runs(0.50, 0.13, 0.12)
    phrases = []
    char = 0
    fallback = ""
    for i, j in groups(voiced, turns, view):
        section = voiced[i:j]
        a, b = section[0].time, section[-1].time
        if j - 1 in points:
            b = max(b, max(points[j - 1]))
        elif len(key(section[-1].text)) > 1:
            b += min(0.18, 0.08 * (len(key(section[-1].text)) - 1))
        text = "".join(v.text for v in section).strip()
        string = key(text)
        begin = char
        char += len(string)
        match = [hits[k] for k in range(begin, char) if k in hits]
        if not string:
            continue
        if not match:
            fallback = "unsupported"
        low, high = (min(match), max(match)) if match else (0, -1)
        other = "".join(x[0] for x in right[low : high + 1])
        speech = clean(text)
        onset = max(lo, a - 0.13)
        release = min(hi, b + 0.23)
        for run in runs:
            if run.start <= a + 0.10 and run.end >= a - 0.10 and abs(a - run.start) < 0.34:
                onset = max(lo, run.start - 0.035)
            if run.end >= b - 0.12 and run.start <= b + 0.05 and abs(b - run.end) < 0.37:
                release = min(hi, run.end + 0.085)
        if phrases:
            previous = phrases[-1].row
            if onset < previous[1]:
                onset = round((a + voiced[i - 1].time) / 2, 3)
                previous[1] = onset
        if lo > 0 and not phrases and onset - lo < 0.40 and view.activity.stats(lo, lo + 0.10)[0] > 0.60:
            fallback = "edge"
        onset, release = round(onset, 3), round(release, 3)
        if release - onset < 0.16:
            return reject("short")
        active, overlap, _, _ = view.activity.stats(onset, release)
        duration = release - onset
        exact = not conflict and string == other and len(match) == len(string)
        long_gap = longest_hole(k in hits for k in range(begin, char))
        unsupported_ctc = longest_hole(k in match for k in range(low, high + 1))
        confidence = sum(u.probability for u in section) / len(section)
        supported = sum(reference[right[k][2]].probability >= 0.52 for k in match)
        # A longer utterance can contain a local mismatch such as a
        # compound written as several kana. Keep both flanks attested.
        flanked = (
            len(string) >= 9
            and confidence >= 0.944
            and len(match) >= 0.72 * max(len(string), len(other))
            and long_gap <= 3
            and unsupported_ctc <= 3
            and any(c in hits for c in range(begin, begin + 2))
            and any(c in hits for c in range(char - 2, char))
            and supported >= len(match) * 0.78
            and overlap < 0.08
            and active >= 0.72
            and view.activity.stable_voice(onset, release)
        )
        safe = bool(
            not conflict
            and speech
            and key(speech) == string
            and not is_outro(text)
            and not noise(text)
            and repetition_count(text) < 3
            and duration >= 0.26
            and duration < 8
            and len(string) <= 44
            and len(string) <= duration * 15 + 2
            and active >= 0.48
            and overlap < 0.16
            and view.voice(onset, release, 0.32) >= min(0.20, 0.40 * duration)
            and confidence >= 0.76
            and len(string) >= 2
            and (
                exact
                or flanked
                or (
                    len(string) >= 7
                    and len(match) >= 0.80 * max(len(string), len(other))
                    and long_gap <= 2
                    and unsupported_ctc <= 2
                )
            )
            and supported >= len(match) * 0.68
            and fragile(other) == fragile(string)
        )
        row = [onset, release, speech or text]
        phrases.append(Phrase(row, len(match), len(string), safe, exact))
        if not safe:
            fallback = "phrase"
    if any(p.row[1] - p.row[0] < 0.25 for p in phrases):
        return reject("short")
    if (
        phrases
        and hi + 0.12 < view.end
        and hi - phrases[-1].row[1] < 0.30
        and view.activity.stats(hi - 0.1, hi + 0.1)[0] > 0.60
    ):
        fallback = "edge"
    extended = len(left) >= 36 and all(p.safe and p.length >= 7 for p in phrases)
    if len(hits) < (0.78 if extended else 0.81) * max(len(left), len(right)):
        fallback = "coverage"
    verified = set(hits.values())
    if longest_hole(k in verified for k in range(len(right))) > (3 if extended else 2):
        fallback = "ctc_gap"
    if fragile("".join(x[0] for x in left)) != fragile("".join(x[0] for x in right)):
        fallback = "meaning"
    if not any(meaningful(p.row[2]) for p in phrases):
        fallback = "weak"
    if not quiet_window(view, lo, hi, [p.row for p in phrases]):
        fallback = "uncovered"
    if any(
        min(x.end, hi) - max(x.start, lo) > 0.23 for x in view.activity.runs(0.53, 0.07, 0.24, channel=-1)
    ):
        fallback = "overlap"
    if turns:
        fallback = "turns"
    if any(p.row[1] - p.row[0] > 0.8 and p.length < 2 for p in phrases):
        fallback = "short"
    return Screening(tuple(phrases), "meaning" if conflict else fallback)
