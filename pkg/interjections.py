"""Find independent speech inside a longer turn, without assigning identities.

Rows on the principal track remain intact. A new reply must be distinguishable
from an alternate phrasing of the main sentence in both the long and short
acoustic observations. An ambiguous mixture yields no additional caption.
"""

from __future__ import annotations
from dataclasses import dataclass
from difflib import SequenceMatcher
import re

import numpy as np

from acoustic import RATE
from agreement import key, meaningful, fragile
from contextual import is_outro, repetition_count
from phrasing import observations, internal_cut
from routing import anchors, clean_edges, flatten
from utterances import text


@dataclass(frozen=True)
class Island:
    start: float
    end: float
    channel: int


def islands(view, lo, hi):
    """A well-supported, bounded secondary voice, in the original time base."""
    for k in range(view.activity.values.shape[1] - 2):
        for item in view.activity.runs(0.5, 0.1, 0.2, k):
            a, b = item.start, item.end
            if not (lo + 0.06 <= a < b <= hi - 0.05 and 0.30 <= b - a <= 2.35):
                continue
            if item.confidence < 0.60 or item.overlap < 0.26 or view.voice(a, b, 0.32) < 0.36 * (b - a):
                continue
            frames = view.activity.frames(a, b)
            # A secondary voice can be quieter overall. Require a run of
            # actual two-voice frames and a local peak on that channel.
            both = (frames[:, 1] >= 0.50) & (frames[:, k + 2] >= 0.60)
            if np.count_nonzero(both) * view.activity.step < 0.13 or np.max(frames[:, k + 2]) < 0.70:
                continue
            yield Island(a, b, k)


def handoff(row, segments, main, secondary, clean):
    """Divide a cue, preserving *all* its words, at a corroborated sentence end."""
    x, y, s = row
    if y - x < 0.90 or len(key(s)) < 6:
        return
    local = [t for t in main if x - 0.02 <= t.time < y + 0.04]
    if key("".join(t.text for t in local)) != key(s):
        return
    if not local or sum(t.probability for t in local) < 0.89 * len(local):
        return
    for i in range(1, len(local)):
        u, v = local[i - 1], local[i]
        if not re.search("[。？！!?]$", u.text) or v.time - u.time < 0.10:
            continue
        left = key("".join(t.text for t in local[:i]))
        right = key("".join(t.text for t in local[i:]))
        if min(len(left), len(right)) < 2:
            continue
        # Both talkers must have time-localized activity. The trailing
        # speaker must outlast the lead one, even if the starts coincide.
        split = round((u.time + v.time) / 2, 3)
        if not x + 0.35 <= split <= y - 0.35:
            continue
        if not any(
            a.channel != b.channel
            and a.start <= split - 0.22
            and split - 0.18 < a.end <= split + 0.44
            and b.start <= split + 0.10
            and b.end >= split + 0.32
            and b.end - a.end >= 0.27
            and a.start < b.end
            and a.end - b.start >= 0.14
            for a in segments
            for b in segments
        ):
            continue
        alignment = anchors(flatten(local), flatten(secondary))
        early = sum(j < len(left) for j in alignment)
        late = len(alignment) - early
        if min(early, late) < 2 or early < 0.5 * len(left) or late < 0.68 * len(right):
            continue
        boundary = next((j for j in range(1, len(s)) if key(s[:j]) == left), None)
        if boundary is None:
            continue
        while boundary < len(s) and s[boundary] in " 　、。！？!?,":
            boundary += 1
        a, b = s[:boundary].strip(), s[boundary:].strip()
        if key(a) != left or key(b) != right or internal_cut(a, b):
            continue
        if not meaningful(a) or not meaningful(b) or clean(a) != a or clean(b) != b:
            continue
        if not re.search(r"[\s。！？!?]$", s[:boundary]):
            continue
        return [[x, split, a], [split, y, b]]


@dataclass(frozen=True)
class Missing:
    start: float
    end: float
    core: str


def omission(row, part, main, secondary):
    """A shadow transcript fills a lexical pause in the principal voice.

    Insist on anchors *on both sides* of a missing phrase. Do not replace
    a disputed noun or interpret a different inflection as a new speaker.
    """
    x, y, line = row
    if not x + 0.10 <= part.start < part.end <= y - 0.27:
        return
    s = key(line)
    tdt = [t for t in main if x - 0.08 <= t.time < y + 0.02]
    if len(s) < 8 or key("".join(t.text for t in tdt)) != s:
        return
    targets = [t for t in secondary if x - 0.08 <= t.time < y + 0.02]
    source = flatten(tdt)
    reference = flatten(targets)
    aligned = anchors(source, reference)
    if len(aligned) < 0.85 * len(s):
        return
    for i, k in sorted(aligned.items()):
        j = aligned.get(i + 1)
        if j is None or i < 1 or i + 3 >= len(s) or not 3 <= j - k - 1 <= 10:
            continue
        if source[i + 1][1] - source[i][1] < 0.63:
            continue
        block = reference[k + 1 : j]
        first, last = block[0][1], block[-1][1]
        if (
            first < part.start - 0.10
            or first > part.end + 0.14
            or last > part.end + 0.46
            or last - first < 0.13
        ):
            continue
        if sum(targets[q].probability for _, _, q in block) < 0.74 * len(block):
            continue
        core = "".join(c for c, _, _ in block)
        if not meaningful(core) or fragile(core) or core in s or len(set(core)) < 3:
            continue
        if SequenceMatcher(None, s, core, autojunk=False).find_longest_match().size >= max(
            3, len(core) * 0.72
        ):
            continue
        yield Missing(first, last, core)


def verify(part, missing, parent, sample, origin, rec, sense, quick, check, clean):
    start, stop, source = parent
    check()
    independent = rec.decode(sample, origin, check)
    available = text(independent)
    if not available or available.score < 0.65 or not available.k.endswith(missing.core):
        return
    if len(available.k) > len(missing.core) + 3:
        return
    last = origin + len(sample) / RATE
    observed = [u for u in independent if origin <= u[0] < last and u[2] >= 0.45]
    if len(observed) < 2 or missing.core[-2:] not in key("".join(u[1] for u in observed)):
        return
    check()
    points, tags = sense.decode(np.pad(sample, (4800, 4800)))
    if "<|ja|>" not in tags or "<|Speech|>" not in tags:
        return
    ctc = clean_edges(observations([(origin + t - 0.30, w, p) for t, w, p in points], origin, last + 0.08))
    if not ctc:
        return
    check()
    fast = quick.decode(sample, 0.0, check)
    check()
    accurate = clean_edges(observations([(origin + t - 0.16, w, p) for t, w, p in fast], origin, last))
    if not accurate or sum(u.probability for u in accurate) < 0.86 * len(accurate):
        return
    line = "".join(u.text for u in accurate).strip()
    s = key(line)
    if not s.endswith(missing.core) or not 3 <= len(s) <= 12 or len(s) - len(missing.core) > 3:
        return
    # Prefix may only be a reaction. Arbitrary added predicates, names
    # and subject changes never qualify.
    if not re.fullmatch("[あえおうんっはー]{0,3}", s[: len(s) - len(missing.core)]):
        return
    if not meaningful(line) or is_outro(line) or repetition_count(line) >= 3 or clean(line) != line:
        return
    if fragile(s) or s in key(source) or key(source) in s:
        return
    a = flatten(accurate)
    b = flatten(ctc)
    match = anchors(a, b)
    if len(match) != len(s) or not b or len(b) > len(s) + 2:
        return
    if sum(ctc[b[j][2]].probability for j in match.values()) < 0.70 * len(match):
        return
    if (
        abs(missing.start - a[len(s) - len(missing.core)][1]) > 0.48
        or abs(missing.end - b[match[len(s) - 1]][1]) > 0.32
    ):
        return
    onset = max(start + 0.04, part.start - 0.035, min(a[0][1], b[match[0]][1]) - 0.14)
    release = min(stop - 0.04, part.end + 0.49, missing.end + 0.19)
    if not 0.43 <= release - onset <= 2.7 or len(s) > 13 * (release - onset) + 1:
        return
    return [round(onset, 3), round(release, 3), line]


def separate(view, rows, lo, hi, audio, rec, sense, quick, check, clean):
    if not rows or not view.peaks or not view.confirmations:
        return rows, []
    pieces = list(islands(view, lo, hi))
    if not pieces:
        return rows, []
    main = clean_edges(observations(view.peaks, lo - 0.16, hi))
    other = clean_edges(observations(view.confirmations, lo, hi))
    if not main or not other:
        return rows, []
    results = []
    edits = []
    attempts = 0
    for row in rows:
        x, y, _ = row
        parts = [p for p in pieces if min(p.end, y) - max(p.start, x) > 0.18]
        pair = handoff(row, parts, main, other, clean) if len(parts) > 1 else None
        if pair:
            results.extend(pair)
            edits.append(("turn", x, y))
            continue
        results.append(row)
        if attempts >= 2 or quick is None:
            continue
        if any(min(z[1], y) - max(z[0], x) > 0.01 for z in rows if z is not row):
            continue
        found = False
        for part in parts:
            if found or attempts >= 2:
                break
            for gap in omission(row, part, main, other):
                if attempts >= 2:
                    break
                if any(gap.core in key(w) for a, b, w in rows if min(b, y + 1.0) > max(a, x - 1.0)):
                    continue
                attempts += 1
                left, right = max(lo, part.start - 0.19), min(hi, part.end + 0.22)
                cut = audio[round((left - view.origin) * RATE) : round((right - view.origin) * RATE)]
                result = verify(part, gap, row, cut, left, rec, sense, quick, check, clean)
                if result:
                    results.append(result)
                    edits.append(("aside", *result[:2]))
                    found = True
                    break
    return sorted(results, key=lambda x: x[0]), edits
