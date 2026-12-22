"""Look for *sustained* speech that a single VAD can miss.

This module has no access to filenames, transcripts, play history or previous
translations. A possible voice region is not a license to emit a caption.
"""

from __future__ import annotations
from dataclasses import dataclass
import math, re

import numpy as np
from agreement import key, meaningful, noise, fragile, ratio
from contextual import is_outro, repetition_count

RATE = 16000


@dataclass(frozen=True)
class Attempt:
    left: float
    right: float
    onset: float
    offset: float
    mean: float
    power: float
    silero: float
    overlap: float

    @property
    def seconds(self):
        return self.offset - self.onset

    def clip(self, audio, origin):
        lo, hi = [round((x - origin) * RATE) for x in (self.left, self.right)]
        if not -1 <= lo < hi <= len(audio) + 1:
            raise ValueError("Bad recovery span")
        return audio[max(0, lo) : hi]


def intervals(view, lo, hi, *, cut=0.46, gap=0.62, minimum=0.58, share=0.36, maximum=0.64):
    if not all(math.isfinite(t) for t in (lo, hi)) or lo >= hi:
        return
    voice = view.activity
    # Bridge only very short gaps between whispered phonemes. Stretches
    # belonging to a different voice must not be decoded as one response.
    runs = voice.runs(cut, gap, 0.17)
    for i, r in enumerate(runs):
        a = max(r.start, lo)
        b = min(r.end, hi)
        if not 0.63 <= b - a <= 9.6:
            continue
        if voice.changes(a + 0.1, b - 0.1):
            continue
        frames = voice.frames(a, b)
        if not len(frames) or not np.isfinite(frames).all():
            continue
        strength = float(np.mean(frames[:, 0]))
        coverage = float(np.mean(frames[:, 0] >= 0.72))
        mix = float(np.mean(frames[:, 1]))
        if strength < minimum or coverage < share or mix > 0.13:
            continue
        if voice.step * np.count_nonzero(frames[:, 1] > 0.54) > 0.18:
            continue
        detected = min(view.voice(a, b, 0.50), b - a)
        # Avoid repeated work on clearly audible dialogue.
        if detected >= (b - a) * maximum:
            continue
        before = a - (runs[i - 1].end if i else view.origin)
        after = (runs[i + 1].start if i + 1 < len(runs) else view.end) - b
        left = max(view.origin, lo, a - min(0.36, max(0.0, before) * 0.5))
        right = min(view.end, hi, b + min(0.40, max(0.0, after) * 0.5))
        if not left <= a < b <= right:
            continue
        yield Attempt(left, right, a, b, strength, coverage, detected, mix)


def overlap(a, b, x, y):
    return max(0.0, min(b, y) - max(a, x))


def targets(case, rows):
    """Indexes of wholly contained pieces. Never split existing cues."""
    found = []
    letters = 0
    for i, (x, y, s) in enumerate(rows):
        span = overlap(x, y, case.onset, case.offset)
        if span <= 0:
            continue
        if x < case.left - 0.085 or y > case.right + 0.085 or span < 0.6 * (y - x):
            return None
        found.append(i)
        letters += len(key(s))
    if len(found) > 1:
        return None
    if found and letters >= max(4, case.seconds * 3.1):
        return None
    return found


@dataclass(frozen=True)
class Reading:
    label: str
    value: str
    reliability: float
    start: float
    end: float

    @property
    def letters(self):
        return key(self.value)


def valid(text, clean):
    if not text or text != text.strip() or not 3 <= len(key(text)) <= 42:
        return False
    if not re.search("[ぁ-ゖァ-ヶ一-鿿]", text) or re.search(r"[\n\r\x00<>|{}\u200b]", text):
        return False
    if is_outro(text) or repetition_count(text) >= 3 or noise(text):
        return False
    k = key(text)
    if len(set(k)) < 3 or any(k.count(k[i : i + 3]) >= 3 for i in range(len(k) - 2)):
        return False
    if not meaningful(text) or key(clean(text)) != k:
        return False
    if re.search(
        r"ご?視聴|[チち][ャゃ][ンん][ネね][ルる]登録|字幕.{0,4}(作成|制作)|お疲れ様でした|ご清聴|ご覧い", text
    ):
        return False
    return True


def reading(case, label, raw, clean):
    if label not in ("reazon", "sense", "haas") or not raw or len(raw) > 100:
        return
    pieces = []
    positions = []
    scores = []
    duration = case.right - case.left
    last = -math.inf
    for t, s, p in raw:
        if (
            not isinstance(s, str)
            or not math.isfinite(t)
            or not math.isfinite(p)
            or not 0 <= p <= 1
            or t < last
        ):
            return
        last = t
        # Reazon is decoded with 0.9 s of padding on each side. An outer
        # token may be emitted in that padding. Keep the spelling as context,
        # never as timed evidence. Do not promote a padded fragment alone.
        if label == "reazon":
            if t < -0.91 or t > duration + 0.91:
                return
        elif t < -0.45 or t > duration + 0.50:
            return
        pieces.append(s)
        if key(s) and label != "reazon":
            positions.append(case.left + t - (0.16 if label == "haas" else 0))
            scores.append(p)
    if label == "reazon":
        from agreement import tokens

        inside = tokens(label, raw, 0.0, duration)
        if key("".join(unit.text for unit in inside)) != key("".join(pieces)):
            return
        for unit in inside:
            if unit.anchored:
                positions.append(case.left + unit.t)
                scores.append(unit.p)
    if len(scores) < 2:
        return
    a, b = positions[0], positions[-1]
    if a < case.onset - 0.48 or b > case.offset + 0.56 or b - a < min(0.31, 0.30 * case.seconds):
        return
    content = "".join(pieces).strip()
    if not valid(content, clean) or len(key(content)) > 3 + case.seconds * 10:
        return
    confidence = sum(scores) / len(scores)
    return Reading(label, content, confidence, a, b)


def independent_sets(case, sense, reazon, haas, clean):
    raw, tags = sense
    # A dedicated no-speech or sound-effect label cannot certify text.
    allow = "<|ja|>" in tags and "<|Speech|>" in tags
    candidates = [reading(case, "reazon", reazon, clean), reading(case, "haas", haas, clean)]
    if allow:
        candidates.append(reading(case, "sense", raw, clean))
    return [r for r in candidates if r]


_DIGITS = "〇一二三四五六七八九"
_NUMBERS = re.compile(r"[0-9〇零一二三四五六七八九十百千万億兆]+(?=[年月日時分秒歳円階番便回度名人])")


def count_key(text):
    """Compare unambiguous spoken counters, never rewrite a subtitle."""

    def digits(m):
        raw = m[0]
        s = raw.replace("零", "〇")
        if len(s) > 8 or re.search("[0-9万億兆]", s):
            return raw
        if all(c in _DIGITS for c in s):
            return "".join(str(_DIGITS.index(c)) for c in s)
        total, scale, pending = 0, 10000, None
        for c in s:
            if c in _DIGITS:
                if pending is not None or c == "〇":
                    return raw
                pending = _DIGITS.index(c)
                continue
            unit = {"十": 10, "百": 100, "千": 1000}[c]
            if unit >= scale:
                return raw
            scale = unit
            total += unit * (pending or 1)
            pending = None
        return str(total + (pending or 0))

    import unicodedata

    return _NUMBERS.sub(digits, unicodedata.normalize("NFKC", text))


def confirm_numbers(text):
    import unicodedata

    # Preserve decimals and signs. A punctuation-free spelling match would
    # otherwise accept "1.5" and "15", or drop a negative quantity.
    return re.findall(r"[+−-]?[0-9]+(?:[.,:/][0-9]+)*", unicodedata.normalize("NFKC", text))


def anchors_by_pair(a, b):
    # Evidence must be independent and temporally compatible. Never use a
    # spelling from one window to complete another window's partial word.
    left, right = count_key(a.value), count_key(b.value)
    if (
        a.label == b.label
        or fragile(left) != fragile(right)
        or confirm_numbers(left) != confirm_numbers(right)
    ):
        return False
    if overlap(a.start, a.end, b.start, b.end) < 0.16:
        return False
    if abs(a.start - b.start) > 0.9 or abs(a.end - b.end) > 0.9:
        return False
    if min(a.reliability, b.reliability) < 0.43 or max(a.reliability, b.reliability) < 0.64:
        return False
    x, y = key(left), key(right)
    if min(len(x), len(y)) < 5:
        return x == y and min(a.reliability, b.reliability) >= 0.65
    return ratio(x, y) >= 0.70 and min(len(x), len(y)) >= 0.68 * max(len(x), len(y))


def elect(items):
    # Pick a complete decoder output. Combining parts of inconsistent
    # utterances is especially risky in Japanese with a final negator.
    candidates = []
    for entry in items:
        # Use the Zipformer turn as a witness only. Its segment boundaries
        # are imprecise even after filtering out padding.
        if entry.label == "reazon":
            continue
        friends = {other.label: other for other in items if anchors_by_pair(entry, other)}
        if not friends:
            continue
        support = sum(ratio(key(count_key(entry.value)), key(count_key(n.value))) for n in friends.values())
        preference = 0.08 if entry.label == "haas" and entry.reliability >= 0.84 else 0.0
        quality = len(friends) + 0.25 * support / len(friends) + entry.reliability * 0.46 + preference
        candidates.append((quality, entry))
    if candidates:
        return max(candidates, key=lambda row: row[0])[1]


def propose(case, rows, readings, clean):
    indices = targets(case, rows)
    if indices is None:
        return
    best = elect(readings)
    if not best or not valid(best.value, clean):
        return
    phrase = best.letters
    if len(phrase) < max(4, 1.4 * case.seconds):
        return
    if best.end - best.start < case.seconds * 0.33:
        return
    a, b = max(case.onset, best.start - 0.26), min(case.offset, best.end + 0.33)
    if b - a < 0.48 or len(phrase) > 3 + 10 * (b - a):
        return
    # Traces must be at the right part of the underlying utterance.
    if best.start > case.offset - 0.30 or best.end < case.onset + 0.30:
        return
    if indices:
        x, y, old = rows[indices[0]]
        t = key(old)
        if len(t) < 3 or t not in phrase or len(phrase) - len(t) < 3:
            return
        if fragile(old) != fragile(best.value) or not overlap(a, b, x, y):
            return
        a, b = min(a, x), max(b, y)
    for i, (x, y, s) in enumerate(rows):
        if i in indices:
            continue
        if overlap(a, b, x, y) > 0.0:
            return
        if min(abs(x - b), abs(a - y)) < 1.1 and (phrase in key(s) or ratio(key(s), phrase) > 0.8):
            return
    return indices, [round(a, 3), round(b, 3), best.value]


# Short answers frequently tokenize to one unit. Only recover a bounded
# response, in a real dialogue, from three independent transcriptions.
_REPLIES = frozenset(
    "はい うん そう そうだ そうか そうね まだ 違う ちがう いいえ いや だめ 駄目 ううん 了解".split()
)


def short_form(raw):
    if not raw or len(raw) > 8:
        return ""
    text = "".join(w for _, w, _ in raw).strip()
    if not re.fullmatch(r"[ぁ-ゖァ-ヶ一-鿿]+[。、!！?？]?", text):
        return ""
    base = key(text)
    return base if base in _REPLIES else ""


def short_reply(case, rows, other, reazon, haas, clean):
    from agreement import tokens

    if targets(case, rows) != [] or not 0.50 <= case.seconds <= 1.55:
        return None
    if case.mean < 0.74 or case.power < 0.62 or case.silero < 0.54 * case.seconds or case.overlap > 0.35:
        return None
    raw, tags = other
    if not {"<|ja|>", "<|Speech|>"}.issubset(tags):
        return None
    k = short_form(raw)
    if not k or short_form(haas) != k or short_form(reazon) != k:
        return None
    # The other lines are used only for time, lexical repetition, and
    # evidence that this is dialogue. Don't pass them back to any model.
    near = [(a, b, key(t)) for a, b, t in rows if a < case.offset + 6.0 and b > case.onset - 6.0]
    if not any(len(t) >= 4 for _, _, t in near):
        return None
    for a, b, t in near:
        if overlap(a, b, case.onset, case.offset) > 0:
            return None
        if b > case.onset - 2.0 and a < case.offset + 2.0 and k in t:
            return None
    clocks = []
    width = case.right - case.left
    for model, source in (("sense", raw), ("reazon", reazon), ("haas", haas)):
        if any(
            not math.isfinite(t)
            or not math.isfinite(p)
            or not 0 <= p <= 1
            or t < (-0.91 if model == "reazon" else -0.10)
            or t > width + (0.91 if model == "reazon" else 0.25)
            for t, _, p in source
        ):
            return None
        points = tokens(model, source, 0.0, width)
        if key("".join(u.text for u in points)) != k:
            return None
        timed = [u for u in points if u.anchored]
        if not timed or (model != "reazon" and len(timed) != len(points)):
            return None
        if min(u.p for u in timed) < (0.61 if model == "sense" else 0.75):
            return None
        if model == "sense" and len(timed) < 2:
            return None
        track = [case.left + u.t - (0.16 if model == "haas" else 0) for u in timed]
        if min(track) < case.onset - 0.12 or max(track) > case.offset + 0.12:
            return None
        clocks.extend(track)
    if max(clocks) - min(clocks) > 0.74:
        return None
    start = max(case.onset, min(clocks) - 0.22)
    end = min(case.offset, max(clocks) + 0.28)
    text = "".join(t for _, t, _ in haas).strip()
    shown = clean(text)
    if end - start < 0.42 or not shown or key(shown) != k or is_outro(shown):
        return None
    return [], [round(start, 3), round(end, 3), shown]


def worth_haas(case, other, reazon, clean):
    # A third model by itself can never establish the content.
    if independent_sets(case, other, reazon, [], clean):
        return True
    sense, tags = other
    return bool(
        {"<|ja|>", "<|Speech|>"}.issubset(tags)
        and short_form(sense)
        and short_form(sense) == short_form(reazon)
    )


def choose(case, rows, other, reazon, haas, clean):
    readings = independent_sets(case, other, reazon, haas, clean)
    normal = propose(case, rows, readings, clean)
    if normal:
        return normal
    return short_reply(case, rows, other, reazon, haas, clean)


def apply(rows, indices, suggestion):
    result = [list(row) for i, row in enumerate(rows) if i not in indices]
    result.append(suggestion)
    result.sort(key=lambda item: item[0])
    return result


def free(rows, lo, hi):
    """Audio that is not already captioned. Includes the ends of the slot."""
    cursor = lo
    for a, b, _ in sorted(rows, key=lambda x: x[0]):
        if b <= lo or a >= hi:
            continue
        if cursor < a:
            yield cursor, min(hi, a)
        cursor = max(cursor, b)
    if cursor < hi:
        yield cursor, hi


def strong_gaps(view, lo, hi, rows):
    # Different problem from a whispered line. Both voice detectors respond,
    # but even the final text has a hole. Only propose a localized re-listen.
    activity = view.activity
    runs = activity.runs(0.56, 0.28, 0.25)
    for start, stop in free(rows, lo, hi):
        if stop - start < 0.52:
            continue
        for run in runs:
            a = max(run.start, start)
            b = min(run.end, stop)
            if not 0.48 <= b - a <= 9.6:
                continue
            silero = min(b - a, view.voice(a, b, 0.43))
            if silero < max(0.20, 0.32 * (b - a)):
                continue
            f = activity.frames(a, b)
            if not len(f) or not np.isfinite(f).all():
                continue
            mean = float(f[:, 0].mean())
            power = float(np.mean(f[:, 0] >= 0.72))
            if mean < 0.68 or power < 0.54:
                continue
            mix = float(f[:, 1].mean())
            # Allow some two-voice presence. Words still need independent
            # acoustic support; no standalone caption from activity alone.
            left = max(a - 0.20, start)
            right = min(b + 0.26, stop)
            yield Attempt(left, right, a, b, mean, power, silero, mix)


def uncaptioned(view, rows, edits, lo, hi):
    """Suggest a purely acoustic check, never text or a context boundary.

    Two detectors see a voice, but not enough agreement about words.
    This may simply be a cough or music. Do not show anything on screen.
    """
    voiced = view.activity.runs(0.60, 0.17, 0.28)
    result = []
    for left, right in free(rows, lo, hi):
        if right - left < 0.48:
            continue
        for span in voiced:
            a, b = max(left, span.start), min(right, span.end)
            if b - a < 0.44:
                continue
            if view.voice(a, b, 0.43) < max(0.20, 0.37 * (b - a)):
                continue
            f = view.activity.frames(a, b)
            if not len(f) or not np.isfinite(f).all():
                continue
            if float(f[:, 0].mean()) < 0.72 or float(np.mean(f[:, 0] >= 0.77)) < 0.46:
                continue
            if any(event in ("weak", "unheard") and overlap(x, y, a, b) > 0.0 for event, x, y in edits):
                continue
            result.append(("unheard", round(a, 3), round(b, 3)))
    return result


def continuous(view, t):
    """Adjacent speech at an internal cut is evidence of a clipped word."""
    # Both sides are present at normal slot boundaries. A real file edge
    # or a new playback epoch may supply no samples on the other side.
    if t - view.origin < 0.18 or view.end - t < 0.18:
        return False
    for a, b in ((t - 0.20, t), (t, t + 0.20)):
        block = view.activity.frames(a, b)
        if not len(block) or not np.isfinite(block).all():
            return True
        if np.mean(block[:, 0] >= 0.58) < 0.50 and view.voice(a, b, 0.46) < 0.096:
            return False
    return True


def cut_word(view, item, lo, hi):
    return (item.onset - lo < 0.10 and continuous(view, lo)) or (
        hi - item.offset < 0.10 and continuous(view, hi)
    )


def plan(view, lo, hi, rows):
    """Run the same location at most once, even if both detectors ask."""
    candidates = []
    for item in (*intervals(view, lo, hi), *strong_gaps(view, lo, hi, rows)):
        if targets(item, rows) is None or cut_word(view, item, lo, hi):
            continue
        if any(overlap(item.onset, item.offset, q.onset, q.offset) > 0.1 for q in candidates):
            continue
        candidates.append(item)
    return sorted(candidates, key=lambda x: x.onset)


def recover(view, rows, lo, hi, audio, independent, sense, quick, check, clean):
    """Recover only within the active window, preserving the immutable input."""
    result = [list(row) for row in rows]
    flagged = []
    for case in plan(view, lo, hi, result):
        check()
        clip = case.clip(audio, view.origin)
        if len(clip) < 400 or not np.isfinite(clip).all() or np.max(abs(clip)) <= 0.0005:
            continue
        check()
        hit = getattr(view, "soft_cache", {}).get(case)
        if hit is None:
            raw = independent.decode(clip, 0.0, check)
            check()
            other = sense.decode(clip)
            check()
            if not worth_haas(case, other, raw, clean):
                continue
            primary = quick().decode(clip, 0.0, check)
        else:
            other, raw, primary = hit
            if not worth_haas(case, other, raw, clean):
                continue
        check()
        proposal = choose(case, result, other, raw, primary, clean)
        if not proposal:
            continue
        indices, row = proposal
        if not lo - 0.00051 <= row[0] < row[1] <= hi + 0.00051:
            continue
        result = apply(result, indices, row)
        flagged.append(("fill", *row[:2]))
    check()
    return result, flagged
