"""Two-way alignment between subtitle candidates and anonymous voice activity.

While the main pass starts from decoded words, this pass starts from intervals
of sound. Never promote a decoder's padding timestamp to a subtitle time.
The final edits require a real voice boundary and independent lexical evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
import re

import numpy as np

from acoustic import RATE
from agreement import key, fragile, noise, meaningful, supported
from contextual import is_outro, repetition_count


@dataclass(frozen=True)
class Utterance:
    left: float
    right: float
    start: float
    end: float
    activity: float
    voiced: float

    @property
    def length(self):
        return self.end - self.start

    def clip(self, audio, origin):
        a = max(0, round((self.left - origin) * RATE))
        b = max(0, round((self.right - origin) * RATE))
        return audio[a:b]

    def overlaps(self, a, b):
        return min(self.end, b) - max(self.start, a) > 0.04


def islands(view, lo, hi):
    """Obtain isolated regions. Padding ends half-way to the next real voice."""
    runs = view.activity.runs(0.56, 0.13, 0.16)
    for i, run in enumerate(runs):
        a, b = run.start, run.end
        duration = b - a
        if not (0.24 <= duration <= 6.5 and lo <= a < b <= hi):
            continue
        if run.confidence < 0.69 or run.overlap > 0.16:
            continue
        if not view.activity.stable_voice(a, b) or view.activity.changes(a + 0.04, b - 0.04):
            continue
        before = a - (runs[i - 1].end if i else view.origin)
        after = (runs[i + 1].start if i + 1 < len(runs) else view.end) - b
        if min(before, after) < 0.14:
            continue
        # Peaks above the mean threshold can be short but genuine simultaneous speech.
        if np.count_nonzero(view.activity.frames(a, b)[:, 1] > 0.52) * view.activity.step > 0.09:
            continue
        voiced = view.voice(a, b, 0.37)
        if voiced < min(0.6, duration * 0.38):
            continue
        left = max(lo, a - min(0.20, before * 0.5))
        right = min(hi, b + min(0.23, after * 0.5))
        if min(a - left, right - b) < 0.06:
            continue
        yield Utterance(round(left, 3), round(right, 3), round(a, 3), round(b, 3), run.confidence, voiced)


@dataclass(frozen=True)
class Text:
    value: str
    score: float

    @property
    def k(self):
        return key(self.value)


def text(points):
    if not points or len(points) > 90:
        return
    if any(
        not isinstance(w, str) or not isfinite(t) or not isfinite(p) or not 0 <= p <= 1
        for t, w, p in points
    ):
        return
    if any(a[0] > b[0] for a, b in zip(points, points[1:])):
        return
    value = "".join(w for _, w, _ in points).strip()
    scores = [p for _, w, p in points if key(w)]
    if not scores or not value or len(value) > 52:
        return
    return Text(value, sum(scores) / len(scores))


def ctc(piece, response, pad=0.0):
    points, tags = response
    if "<|ja|>" not in tags or "<|Speech|>" not in tags:
        return
    result = text(points)
    if not result:
        return
    # CTC peaks must fall on the voiced region, not just in the input clip.
    if any(
        not (piece.start - 0.12 <= piece.left + t - pad <= piece.end + 0.08) for t, w, _ in points if key(w)
    ):
        return
    return result


def acceptable(value, clean):
    raw = key(value)
    return bool(
        raw
        and re.fullmatch("[ぁ-ゖァ-ヶ一-鿿々ー]+", raw)
        and not re.match("[ーっょゃゅぁぃぅぇぉ]", raw)
        and not noise(raw)
        and not is_outro(value)
        and repetition_count(value) < 3
        and key(clean(value)) == raw
    )


def neighbours(piece, rows):
    before = [r for r in rows if r[1] <= piece.start and r[1] >= piece.start - 4.5]
    after = [r for r in rows if r[0] >= piece.end and r[0] <= piece.end + 4.5]
    if before:
        yield before[-1]
    if after:
        yield after[0]


def potential(piece, rows):
    if piece.length > 2.8 or piece.activity < 0.78 or piece.voiced < max(0.19, piece.length * 0.46):
        return False
    # Do not propose a word in a continuous cue, even at its very edge.
    if any(a < piece.end + 0.06 and b > piece.start - 0.06 for a, b, _ in rows):
        return False
    return any(not noise(t) for a, b, t in neighbours(piece, rows))


def answer(piece, rows, sample, independent, sense, check, clean, witness=None):
    """Independent local RNNT and CTC. A shifted CTC run is never a third vote."""
    if len(sample) < 400 or np.max(np.abs(sample)) <= 0.0005:
        return
    check()
    first = text(independent.decode(sample, 0.0, check))
    if not first or first.score < 0.64 or not acceptable(first.value, clean):
        return
    k = first.k
    if len(k) > min(19, 2 + int(piece.length * 10)):
        return
    adjacent = list(neighbours(piece, rows))
    long_match = bool(witness and witness.k == k and witness.score >= 0.80)
    if len(k) <= 2:
        anchored = len(adjacent) >= 2 or (
            len(k) == 2
            and long_match
            and any(meaningful(t) and b <= piece.start <= b + 1.75 for _, b, t in adjacent)
        )
        if not anchored or piece.activity < 0.81 or piece.voiced < piece.length * 0.58:
            return
        # An isolated phoneme requires established speech on both sides.
        if any(noise(t) or key(t) == k for _, _, t in adjacent):
            return
        if len(k) == 1 and (
            k in "んっはがのにてとをでよねかもぞさわやら" or first.score < 0.74 or piece.length > 0.85
        ):
            return
    elif not meaningful(first.value) or len(set(k)) < 2:
        return
    if len(k) > 2 and re.search("(?:を|が|では|けど|から|のに|ですし|でしょか|っ)$", k):
        return
    if any(
        len(k) >= 2 and k in key(t) and min(abs(a - piece.end), abs(b - piece.start)) < 0.75
        for a, b, t in adjacent
    ):
        return
    check()
    primary = ctc(piece, sense.decode(sample))
    match = primary if primary and primary.k == k else None
    if not match and (not long_match or len(k) > 4):
        return
    if fragile(k) and not long_match:
        return
    if len(k) == 1 or not match or (match.score < 0.63 and not long_match):
        check()
        second = ctc(piece, sense.decode(np.pad(sample, (5600, 5600))), 0.35)
        if not second or second.k != k or second.score < 0.50:
            return
        if match and match.score < 0.42:
            return
        if len(k) == 1 and (not match or (min(match.score, second.score) < 0.54 and not long_match)):
            return
        if not match or second.score > match.score:
            match = second
    if match.score < (0.38 if long_match else 0.55):
        return
    if min(first.score, match.score) < 0.74 and len(k) >= 3 and not long_match:
        return
    # No padding timestamp from the RNNT is used, including for single kana.
    check()
    a = max(
        piece.left,
        piece.start - 0.065,
        max((r[1] for r in rows if r[1] <= piece.start), default=piece.left),
    )
    b = min(
        piece.right, piece.end + 0.11, min((r[0] for r in rows if r[0] >= piece.end), default=piece.right)
    )
    if b - a < 0.32 or not acceptable(match.value, clean):
        return
    return [round(a, 3), round(b, 3), clean(match.value)]


def between(events, piece):
    return text([(t, w, p) for t, w, p in events if piece.start - 0.11 <= t < piece.end + 0.10 and key(w)])


def observe(piece, rows, audio, view, independent, sense, check, clean):
    if not potential(piece, rows):
        return
    clip = piece.clip(audio, view.origin)
    return answer(piece, rows, clip, independent, sense, check, clean, between(view.peaks, piece))


def audition(view, rows, lo, hi, audio, independent, sense, check, clean):
    """One stage, one decision per region. Insertions cannot support each other."""
    original = [list(row) for row in rows]
    result = []
    edits = []
    for piece in islands(view, lo, hi):
        check()
        row = observe(piece, original, audio, view, independent, sense, check, clean)
        if row and (not result or row[0] >= result[-1][1]):
            result.append(row)
            edits.append(("fill", row[0], row[1]))
    check()
    if result:
        original = sorted(original + result, key=lambda r: r[0])
    return original, edits


def local_windows(view, rows, lo, hi):
    """Spend extra TDT work on ambiguous exchanges, not continuous easy speech.

    Ranking is local to this request. An extra crop of the same recognizer
    never receives another vote. A seek invalidates the entire request.
    """
    from evidence import grid
    from agreement import matching_readings, parts, questionable

    whole = list(parts("haas", view.peaks, lo, hi))
    overlap = view.activity.runs(0.52, 0.08, 0.17, -1)
    priority = []
    for region in overlap:
        x, y = max(lo, region.start), min(hi, region.end)
        if y - x < 0.15 or view.voice(x - 0.2, y + 0.2) < 0.19:
            continue
        priority.append((x, y, 1.5))
    for r in rows:
        a, b, t = r
        if b - a < 0.40 or not meaningful(t) or supported(t, a, b, whole):
            continue
        if view.voice(a, b, 0.32) < 0.24 or view.activity.stats(a, b)[0] < 0.50:
            continue
        # Agreement on the start of a long word with a different ending
        # merits more weight than an unanchored fragment at a window edge.
        readings = list(matching_readings(r, view.readings))
        core = key(t)
        if len(core) >= 7 and not any(core in u.k for u in readings):
            from difflib import SequenceMatcher

            alternatives = {
                p.engine
                for p in readings
                if p.score >= 0.60
                and len(p.k) >= 6
                and SequenceMatcher(None, core, p.k, autojunk=False).find_longest_match().size >= 4
            }
            if len(alternatives) >= 2:
                priority.append((a, b, 2.0))
                continue
        if questionable(r, view.readings, view.activity):
            priority.append((a, b, 1.8))
        elif len(core) >= 4 and not any(
            a - 0.10 <= stamp < b + 0.10 for stamp, w, p in view.peaks if key(w)
        ):
            priority.append((a, b, 1.0))
    if not priority:
        return
    candidates = []
    for a, b in grid(view.origin, view.end, lo, hi, 4, 6.0):
        if b - a < 2.2 or (a == lo and b == hi):
            continue
        if view.voice(a, b, 0.32) < 0.50 or view.activity.stats(a, b)[0] < 0.20:
            continue
        values = []
        for x, y, risk in priority:
            n = max(0.0, min(y, b) - max(x, a))
            edge = min((x + y) / 2 - a, b - (x + y) / 2)
            score = risk * min(1.0, n / (y - x)) * max(0.0, min(1.0, edge / 0.95))
            if y - x < 4.2 and n < y - x - 0.05:
                score *= 0.25
            values.append(score)
        candidates.append((a, b, values))
    covered = set()
    for _ in range(3):
        if not candidates:
            break

        def value(row):
            return sum(v for i, v in enumerate(row[2]) if i not in covered)

        chosen = max(candidates, key=value)
        if value(chosen) < 0.65:
            break
        covered.update(i for i, x in enumerate(chosen[2]) if x > 0.36)
        candidates.remove(chosen)
        yield chosen[:2]


def regional(view, rows, lo, hi, audio, quick, check):
    from agreement import parts

    def trusted(points, a, b):
        for part in parts("haas", points, a, b):
            if part.score < 0.64 or part.t1 < lo or part.t0 >= hi or is_outro(part.text):
                continue
            x, y = max(lo, part.t0 - 0.18), min(hi, part.t1 + 0.22)
            if view.activity.stats(x, y)[0] < 0.37 or view.voice(x, y) < 0.096:
                continue
            yield part

    extra = list(trusted(view.peaks, lo, hi))
    if rows:
        for a, b in local_windows(view, rows, lo, hi):
            check()
            clip = audio[max(0, round((a - view.origin) * RATE)) : max(0, round((b - view.origin) * RATE))]
            raw = quick.decode(clip, 0.0, check)
            check()
            peaks = [(round(a + t - 0.16, 3), w, p) for t, w, p in raw]
            extra.extend(trusted(peaks, a, b))
    check()
    return extra
