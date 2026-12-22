"""Match independently segmented speech to whole alternatives in media time.

The two recognizers frequently disagree about punctuation and cue count. A
window-wide veto loses good utterances, while choosing unrelated characters can
invent words. One transition consumes a contiguous block in both sequences.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from math import isfinite
import re

import numpy as np

from agreement import fragile, key, noise, meaningful
from contextual import is_outro, repetition_count
from routing import Unit, anchors, clean_edges, flatten, groups, longest_hole


@dataclass(frozen=True)
class Clause:
    start: float
    end: float
    text: str
    agreement: int
    rate: float
    confidence: float
    longest: int
    position: tuple
    voice: float
    certain: float
    witnesses: str

    @property
    def k(self):
        return key(self.text)


def observations(items, lo, hi):
    if not items or len(items) > 460:
        return []
    out = []
    for t, w, p in items:
        if not (isinstance(w, str) and isfinite(t) and isfinite(p) and 0 <= p <= 1):
            return []
        if out and out[-1].time > t + 0.0001:
            return []
        if lo <= t < hi:
            out.append(Unit(t, w, p))
    return out


def propose(view, lo, hi, clean):
    """Find a time-ordered CTC path for the TDT units, once for all clauses."""
    source = clean_edges(observations(view.peaks, lo - 0.16, hi))
    target = clean_edges(observations(view.confirmations, lo, hi))
    if not source or not target:
        return
    x, y = flatten(source), flatten(target)
    matched = anchors(x, y)
    if not matched:
        return
    turns = view.activity.changes(lo, hi)
    runs = view.activity.runs(0.50, 0.13, 0.12)
    bounds = [0]
    for u in source:
        bounds.append(bounds[-1] + len(key(u.text)))
    for i, j in groups(source, turns, view):
        token = source[i:j]
        n, m = bounds[i], bounds[j]
        size = m - n
        if not 2 <= size <= 44:
            continue
        hits = [matched[c] for c in range(n, m) if c in matched]
        if len(hits) < 2 or len(hits) < 0.46 * size:
            continue
        reliable = sum(target[y[z][2]].probability >= 0.53 for z in hits)
        support = reliable / len(hits)
        if support < 0.57:
            continue
        conf = sum(u.probability for u in token) / len(token)
        if conf < 0.80:
            continue
        raw = "".join(u.text for u in token).strip()
        line = clean(raw)
        if not line or key(line) != key(raw) or not meaningful(line) or is_outro(line):
            continue
        # Preserve any surrounding questions. Never turn a fragment into a
        # statement just because the decoder predicts a period.
        first = token[0].time
        last = token[-1].time
        if n in matched:
            first = min(first, y[matched[n]][1])
        if m - 1 in matched:
            last = max(last, y[matched[m - 1]][1])
        else:
            last += min(0.24, (len(key(token[-1].text)) - 1) * 0.08)
        a, b = first - 0.14, last + 0.26
        for run in runs:
            if run.start - 0.11 <= first <= min(run.end, run.start + 0.33):
                a = run.start - 0.035
            if max(run.start, run.end - 0.41) <= last <= run.end + 0.13:
                b = run.end + 0.085
        a, b = round(max(lo, a), 3), round(min(hi, b), 3)
        if not 0.30 <= b - a <= 7.4 or size > 15 * (b - a) + 2:
            continue
        active, overlap, _, _ = view.activity.stats(a, b)
        if active < 0.55 or overlap > 0.13 or view.activity.changes(a + 0.06, b - 0.06):
            continue
        if not view.activity.stable_voice(a, b):
            continue
        if np.count_nonzero(view.activity.frames(a, b)[:, 1] >= 0.50) * view.activity.step > 0.11:
            continue
        voice = view.voice(a, b, 0.34) / (b - a)
        if voice < 0.45:
            continue
        hole = longest_hole(c in matched for c in range(n, m))
        rate = len(hits) / max(size, hits[-1] - hits[0] + 1)
        other = "".join(char for char, stamp, _ in y if a - 0.06 <= stamp < b + 0.045)
        yield Clause(a, b, line, len(hits), rate, conf, hole, (first, last), voice, support, other)


def internal_cut(before, after):
    if not before or not after or re.search("[。?？！!、，,]$", before):
        return False
    if before.endswith(("っ", "ッ")) and re.match("[ぁ-ゖァ-ヶ]", after):
        return True
    if (
        re.match("[ァ-ヶー]", before[-1])
        and re.match("[ァ-ヶー]", after)
        and min(len(before), len(after)) <= 2
    ):
        return True
    if re.match("[ぁぃぅぇぉゃゅょァィゥェォャュョー]", after):
        return True
    return bool(
        re.search("(?:て|で)$", before) and re.fullmatch("い(?:た|る|ます|ました|ない|く)[。？！?]?", after)
    )


def fragments(rows, clause):
    if len(rows) < 2:
        return False
    if key("".join(t for a, b, t in rows)).replace("ー", "") != clause.k.replace("ー", ""):
        return False
    for x, y in zip(rows, rows[1:]):
        if y[0] - x[1] > 0.23 or not internal_cut(x[2], y[2]):
            return False
    return True


def spans(s, t):
    return SequenceMatcher(None, s, t, autojunk=False).get_matching_blocks()


def sensitive(s):
    # Only compare time-aligned words. Never substitute a different
    # amount, actor, prohibition or negative polarity based on fluency.
    return fragile(s), re.findall(
        r"[零〇一二三四五六七八九十百千万億]+|"
        r"(?:母|父|夫|妻|弟|妹|兄|姉|娘|息子|先生|子供|社長)|"
        r"(?:行か?ない|ぬ|ず|禁|未|違|拒|無|不|いや|やめ|駄|殺|怖|痛|嫌|知ら|やだ)|"
        r"[一-鿿ぁ-ゖ]{1,3}(?:さん|ちゃん|くん|さま|様|氏)",
        key(s),
    )


def evidence_strength(old, clause):
    """Return zero on a conflict, otherwise the benefit of using this whole cue."""
    source = "".join(t for a, b, t in old)
    s, t = key(source), clause.k
    if not s or not t or not 0.45 <= len(s) / len(t) <= 1.65:
        return 0.0
    if sensitive(s) != sensitive(t) or is_outro(source) or repetition_count(source) >= 3:
        return 0.0
    if any(re.search("[!！?？。]", r[2]) for r in old[:-1]):
        return 0.0
    if re.search("[?？]", source) and not re.search("[?？]", clause.text):
        return 0.0
    if any(b[0] - a[1] > 0.55 for a, b in zip(old, old[1:])):
        return 0.0
    if s == t:
        return 1.0 if clause.rate >= 0.74 and fragments(old, clause) else 0.0
    if len(t) < 4:
        return 0.0
    # A strong middle cannot validate a different, unanchored first word.
    # Also reject clipping a whole answer off either end of the block.
    external = clause.witnesses
    if s.startswith(t) or s.endswith(t):
        return 0.0
    if t.endswith(s) or t.startswith(s):
        if len(t) - len(s) > 3 or t not in external:
            return 0.0
        if t.endswith(s) and t[0] in "をはにがでとものへてっー":
            return 0.0
    if len(old) > 1 and any(len(key(a[2])) <= 3 and key(a[2]) not in t for a in (old[0], old[-1])):
        return 0.0
    mapping = spans(s, t)
    same = sum(m.size for m in mapping)
    broken = max(
        (max(m2.a - (m1.a + m1.size), m2.b - (m1.b + m1.size)) for m1, m2 in zip(mapping, mapping[1:])),
        default=0,
    )
    broken = max(broken, mapping[0].a, mapping[0].b)
    similarity = same / max(len(s), len(t))
    if similarity < 0.58 or broken > 5 or min(clause.agreement, same) < 3:
        return 0.0
    # A bare answer at either edge is a different line. A stronger
    # transcription of the rest of the line cannot take its place.
    if len(old) > 1:
        if any(key(o[2]) in ("はい", "うん", "そう", "いや", "え", "いいえ", "違う") for o in old):
            return 0.0
        if any(not key(o[2]) or noise(o[2]) for o in old):
            return 0.0
    if (
        len(t) >= 10
        and clause.confidence >= 0.952
        and clause.rate >= 0.63
        and clause.certain >= 0.68
        and similarity >= 0.665
        and clause.longest <= 4
        and clause.voice >= 0.56
    ):
        return 2.0 + similarity + clause.rate
    if (
        clause.confidence >= 0.90
        and clause.rate >= 0.86
        and clause.longest <= 2
        and similarity >= 0.75
        and broken <= 3
    ):
        return 1.0 + similarity + clause.rate
    return 0.0


def proposal(view, rows, i, j, phrase, lo, hi):
    selected = rows[i:j]
    start, end = selected[0][0], selected[-1][1]
    a, b = phrase.start, phrase.end
    if not a - 0.82 <= start <= a + 0.54 or not b - 0.55 <= end <= b + 0.6:
        return
    if start < lo - 0.001 or end > hi + 0.001 or end - start > 7.5:
        return
    left = rows[i - 1][1] if i else lo
    right = rows[j][0] if j < len(rows) else hi
    if left > a + 0.13 or right < b - 0.16:
        return
    if view.activity.changes(min(start, a) + 0.04, max(end, b) - 0.04):
        return
    weight = evidence_strength(selected, phrase)
    if weight <= 0:
        return
    if i and start - left < 0.2 and internal_cut(rows[i - 1][2], selected[0][2]):
        return
    if j < len(rows) and right - end < 0.2 and internal_cut(selected[-1][2], rows[j][2]):
        return
    if (
        i
        and start - left < 0.44
        and not key(selected[0][2]).startswith(phrase.k[:1])
        and (phrase.k.startswith(key(rows[i - 1][2])[-1:]) or len(key(rows[i - 1][2])) <= 2)
    ):
        return
    if (
        j < len(rows)
        and right - end < 0.44
        and not key(selected[-1][2]).endswith(phrase.k[-1:])
        and (phrase.k.endswith(key(rows[j][2])[:1]) or len(key(rows[j][2])) <= 2)
    ):
        return
    x, y = round(max(left, a), 3), round(min(b, right), 3)
    if y - x < 0.28:
        return
    # A single disputed edge in a long utterance is not enough to overrule
    # an adjacent cue. Require the two clocks to agree on the full span.
    overlap = min(end, y) - max(start, x)
    ratio = overlap / max(end - start, y - x)
    if ratio < 0.61:
        return
    return (weight * len(phrase.k) * ratio, [x, y, phrase.text])


def assemble(view, rows, lo, hi, clean):
    """Choose a non-overlapping, monotone set of edits. Always allow no edit."""
    if not rows or len(rows) > 120:
        return rows, []
    candidates = list(propose(view, lo, hi, clean))
    if not candidates:
        return rows, []
    scores = [(0.0, []) for _ in range(len(rows) + 1)]
    for phrase in candidates:
        current = scores[:]
        for j in range(1, len(scores)):
            if current[j - 1][0] > current[j][0]:
                current[j] = current[j - 1]
            if abs(rows[j - 1][1] - phrase.end) > 0.61:
                continue
            for i in range(max(0, j - 5), j):
                option = proposal(view, rows, i, j, phrase, lo, hi)
                if not option:
                    continue
                change, row = option
                value, chosen = scores[i]
                if chosen and row[0] < chosen[-1][-1][1]:
                    continue
                if value + change > current[j][0]:
                    current[j] = value + change, chosen + [(i, j, row)]
        scores = current
    out = []
    events = []
    prior = 0
    for i, j, row in scores[-1][1]:
        out.extend(rows[prior:i])
        out.append(row)
        events.append(("reread", row[0], row[1]))
        prior = j
    out.extend(rows[prior:])
    return out, events


@dataclass(frozen=True)
class Incomplete:
    index: int
    units: tuple
    start: float
    end: float


def incomplete(view, rows, lo, hi):
    """Speech may be present on the turn clock even where Silero falls quiet.

    Only try to extend an existing, time-anchored fragment. Never add a
    new line based on the language, music tag or the same decoder twice.
    """
    if not rows or not view.peaks:
        return
    units = clean_edges(observations(view.peaks, lo - 0.16, hi))
    for i, j in groups(units, view.activity.changes(lo, hi), view):
        block = tuple(units[i:j])
        a, b = block[0].time, block[-1].time
        source = "".join(u.text for u in block)
        s = key(source)
        if not 7 <= len(s) <= 34 or not meaningful(source) or not 0.80 <= b - a <= 4.6:
            continue
        if sum(u.probability for u in block) < 0.92 * len(block):
            continue
        left, right = max(lo, a - 0.16), min(hi, b + 0.31)
        near = [k for k, (x, y, _) in enumerate(rows) if min(y, right) - max(x, left) > 0.10]
        if len(near) != 1:
            continue
        k = near[0]
        x, y, line = rows[k]
        old = key(line)
        if not (2 <= len(old) <= len(s) * 0.72 and s.count(old) == 1 and meaningful(line)):
            continue
        if x < left - 0.24 or y > right + 0.24 or y - x < 0.25 or re.search("[!！?？。]$", line):
            continue
        if right - y < 0.40 and x - left < 0.40:
            continue
        if k and rows[k - 1][1] > left + 0.10 or k + 1 < len(rows) and rows[k + 1][0] < right - 0.10:
            continue
        active, ov, _, _ = view.activity.stats(left, right)
        if active < 0.64 or ov > 0.10 or not view.activity.stable_voice(left, right):
            continue
        if view.activity.changes(left, right) or view.voice(left, right, 0.24) < 0.064:
            continue
        if view.voice(left, right, 0.34) > 0.65 * (right - left):
            continue
        # The original words must themselves occur in the timed fragment.
        z = s.index(old)
        marks = flatten(block)[z : z + len(old)]
        if not (x - 0.20 <= marks[0][1] <= marks[-1][1] <= y + 0.18):
            continue
        yield Incomplete(k, block, left, right)


def support_indices(text, comparison):
    if not comparison:
        return set()
    tokens = flatten(comparison)
    return {i for i, j in anchors(text, tokens).items() if comparison[tokens[j][2]].probability >= 0.32}


def extended(view, rows, cut, local, witness, lo, hi, clean):
    """Prefer one complete reading. Withhold on a disputed edge/actor.

    'local' and cut.units come from the same transducer. The independent
    support below counts only CTC and a different recognizer (Reazon).
    """
    k = cut.index
    x, y, old = rows[k]
    text = "".join(t.text for t in local).strip()
    if not local or not meaningful(text) or is_outro(text) or not meaningful(old):
        return
    s = key(text)
    known = key(old)
    if not 7 <= len(s) <= 36 or s.count(known) != 1 or len(s) - len(known) < 3:
        return
    if sum(u.probability for u in local) < 0.93 * len(local):
        return
    if clean(text) != text and key(clean(text) or "") != s:
        return
    if "?" in old or "？" in old:
        return
    first, last = local[0].time, local[-1].time
    start, end = max(lo, first - 0.17), min(hi, last + 0.28)
    if k:
        start = max(start, rows[k - 1][1])
    if k + 1 < len(rows):
        end = min(end, rows[k + 1][0])
    if (
        start > first + 0.02
        or end < last + 0.04
        or start > x + 0.2
        or end < y - 0.23
        or not 1.0 <= end - start <= 5.95
    ):
        return
    if start < cut.start - 0.54 or end > cut.end + 0.88 or len(s) > 13 * (end - start) + 1:
        return
    active, overlap, _, _ = view.activity.stats(start, end)
    if (
        active < 0.64
        or overlap > 0.10
        or not view.activity.stable_voice(start, end)
        or view.activity.changes(start, end)
    ):
        return
    source = flatten(local)
    idx = s.index(known)
    if not x - 0.20 <= source[idx][1] <= source[idx + len(known) - 1][1] <= y + 0.20:
        return
    original = support_indices(source, cut.units)
    if len(original) < 0.72 * len(s) or len(original) < 0.87 * len(flatten(cut.units)):
        return
    ctc = support_indices(source, witness)
    if len(ctc) < max(4, 0.58 * len(s)):
        return
    confirmations = set(ctc)
    for take in view.readings:
        if take.engine != "reazon" or take.score < 0.52 or take.t1 < start - 0.24 or take.t0 > end + 0.24:
            continue
        observations = [Unit(u.t, u.text, u.p) for u in take.units if u.anchored]
        confirmations.update(support_indices(source, observations))
    if len(confirmations) < 0.87 * len(s) or longest_hole(i in confirmations for i in range(len(s))) > 1:
        return
    if not {0, len(s) - 1}.issubset(confirmations):
        return
    # A difference in names, count, negation or the subject cannot be
    # licensed by a majority of unrelated words elsewhere in a long line.
    if fragile(text) != fragile(old):
        return
    for critical in sensitive(text)[1]:
        if critical not in known:
            at = s.index(critical)
            if not set(range(at, at + len(critical))).issubset(ctc):
                return
    if sensitive(text)[1] and len(sensitive(text)[1]) != len(set(sensitive(text)[1])):
        return
    return [round(start, 3), round(end, 3), clean(text)]


def unmask(view, rows, lo, hi, audio, quick, sense, check, clean, level):
    """Re-listen to at most two clipped phrases using the existing 6 s grid."""
    from harmonic import suppress
    from evidence import grid, audio_slice

    choices = list(incomplete(view, rows, lo, hi))
    if not choices:
        return rows, []
    out = list(rows)
    edits = []
    windows = list(grid(view.origin, view.end, lo, hi, 4, 6.0))
    attempts = 0
    for item in choices:
        if attempts >= 2:
            break
        a, b = item.start, item.end
        valid = [(x, y) for x, y in windows if x <= a + 0.02 and b - 0.02 <= y and y - x >= 2.0]
        if not valid:
            continue
        left, right = max(valid, key=lambda pair: min(a - pair[0], pair[1] - b))
        check()
        attempts += 1
        cut = audio_slice(audio, view.origin, left, right)
        raw = quick.decode(cut, 0.0, check)
        check()
        readings = clean_edges(
            observations([(round(left + t - 0.16, 3), w, p) for t, w, p in raw], left - 0.16, right)
        )
        local = [u for u in readings if max(a - 0.33, lo - 0.04) <= u.time < min(b + 0.65, hi)]
        if not local:
            continue
        filtered = suppress(cut)
        check()
        points, tags = sense.decode(level(filtered) if level else filtered)
        check()
        if "<|ja|>" not in tags or not ("<|Speech|>" in tags or "<|BGM|>" in tags):
            continue
        witness = clean_edges(observations([(round(left + t, 3), w, p) for t, w, p in points], left, right))
        replacement = extended(view, out, item, local, witness, lo, hi, clean)
        if replacement:
            out[item.index] = replacement
            edits.append(("reread", *replacement[:2]))
    return out, edits
