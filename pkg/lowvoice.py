"""Adaptive Japanese route for low-voiced single-speaker passages.

No text from clips or references is embedded here. All hypotheses are
local to the current PCM window. A reading can stand on its own only
with lexical and timing evidence from multiple decoder families.
"""

from dataclasses import dataclass, replace
import numpy as np
from hushed import (
    RATE,
    key,
    intervals,
    free,
    continuous,
    anchors_by_pair,
    elect,
    confirm_numbers,
    count_key,
    ratio,
    fragile,
    overlap,
    apply,
    propose,
    independent_sets,
    valid,
    worth_haas,
    repetition_count,
    is_outro,
)


def whisper_spans(view, lo, hi):
    """Consider an independent whole-window transcript only when soft
    phonation is sustained across distinct utterances by one local speaker.
    Ordinary dialogue and scattered sounds go to the regular models.
    """
    if hi - lo < 3.5:
        return ()
    if view.voice(lo, hi, 0.50) > 0.34 * (hi - lo):
        return ()
    d = view.activity
    f = d.frames(lo, hi)
    if not len(f) or not np.isfinite(f).all():
        return ()
    active = float(np.count_nonzero(f[:, 0] >= 0.60)) * d.step
    if active < max(2.6, 0.28 * (hi - lo)) or view.voice(lo, hi, 0.50) > 0.38 * active:
        return ()
    if float(np.mean(f[:, 1])) > 0.075 or d.step * np.count_nonzero(f[:, 1] > 0.53) > 0.18:
        return ()
    if d.changes(lo, hi) or not d.stable_voice(lo, hi):
        return ()
    spans = tuple(intervals(view, lo, hi))
    if not 2 <= len(spans) <= 8:
        return ()
    # Do not lose an uncovered interjection, even if the long sentences
    # sound very clear. High activity must all be in the proposed ranges.
    islands = [(t.onset, t.offset, "") for t in spans]
    left_over = 0.0
    for a, b in free(islands, lo, hi):
        weak = d.frames(a, b)
        amount = d.step * np.count_nonzero(weak[:, 0] >= 0.60)
        if amount > 0.14 or view.voice(a, b, 0.46) > 0.16:
            return ()
        left_over += amount
    if left_over > 0.22:
        return ()
    return spans


def matched_reading(case, decisions, clean, *, starts=False, ends=False):
    chosen = elect(decisions)
    if not chosen or chosen.label != "haas" or chosen.reliability < 0.84:
        return
    if chosen.end - chosen.start < 0.43 * case.seconds:
        return
    codes = key(count_key(chosen.value))
    short = len(codes) < 5
    if len(codes) < max(4, 1.85 * case.seconds) or (starts or ends) and len(codes) < 7:
        return
    if short and (not confirm_numbers(count_key(chosen.value)) or chosen.reliability < 0.90):
        return
    others = []
    for peer in decisions:
        if not anchors_by_pair(chosen, peer) or peer.reliability < 0.65:
            continue
        letters = key(count_key(peer.value))
        if ratio(codes, letters) < 0.80 or short and (codes != letters or peer.reliability < 0.75):
            continue
        if starts and (chosen.start > case.onset + 0.48 or codes[:2] != letters[:2]):
            continue
        if ends and (chosen.end < case.offset - 0.48 or codes[-2:] != letters[-2:]):
            continue
        others.append(peer)
    if not others:
        return
    answer = propose(case, [], [chosen, *others], clean)
    if answer:
        return answer[1]


EDGE = 1.8


@dataclass(frozen=True)
class Handoff:
    left: str
    right: str
    clock: float


def unit_split(a, b):
    """Reject a split inside a loanword, a number or a Latin word."""
    if not a or not b:
        return False
    if b[0] in "ァィゥェォャュョッーぁぃぅぇぉゃゅょっ":
        return False

    def kind(c):
        if "ァ" <= c <= "ヿ":
            return 1
        if c.isdigit() or c in "〇零一二三四五六七八九十百千万億兆":
            return 2
        if c.isascii() and c.isalpha():
            return 3
        return 0

    return not kind(a[-1]) or kind(a[-1]) != kind(b[0])


def boundary(haas, cut):
    # This guide is decoded from the same fixed interval on either side.
    # It is used for alignment only. Its words never become subtitle text.
    rank = []
    edges = [(cut - EDGE + t - 0.16, s, p) for t, s, p in haas if key(s)]
    for i, (t, s, p) in enumerate(edges):
        if not i or not abs(t - cut) <= 0.36:
            continue
        previous, word, q = edges[i - 1]
        if not 0 <= t - previous < 0.56 or not 0.66 <= min(p, q) <= 1.0:
            continue
        if not unit_split(word, s):
            continue
        head = key("".join(row[1] for row in edges[:i]))
        tail = key("".join(row[1] for row in edges[i:]))
        if min(len(head), len(tail)) < 2:
            continue
        # Prefer the onset nearest to the split, with a small preference
        # for an attested particle boundary.
        distance = abs(t - cut)
        if head.endswith(("は", "を", "が", "から", "に", "と", "まで", "で", "も", "た")):
            distance -= 0.055
        rank.append((distance, i, Handoff(head[-2:], tail[:2], t)))
    return min(rank)[2] if rank else None


def locate(haas, origin, guide):
    if not guide:
        return
    head, tail = guide.left, guide.right
    raw = "".join(x[1] for x in haas)
    flat = key(raw)
    if flat.count(head + tail) != 1:
        return
    for i, (t, s, p) in enumerate(haas):
        if i == 0 or not key(s) or abs(origin + t - 0.16 - guide.clock) > 0.28:
            continue
        if not 0.65 <= p <= 1.0:
            continue
        first = "".join(x[1] for x in haas[:i])
        last = "".join(x[1] for x in haas[i:])
        if key(first).endswith(head) and key(last).startswith(tail):
            return i
    return None


def covered_words(whole, kept, choices, at_start):
    # Agreement about the far side of a cut cannot stand in for support
    # for the displayed text. Require compatible words in this half too.
    from difflib import SequenceMatcher

    evidence = next((v for v in choices if v.label == "haas"), None)
    if not evidence:
        return False
    body = key(whole)
    fragment = key(kept)
    a = len(body) - len(fragment) if at_start else 0
    b = a + len(fragment)
    for peer in choices:
        if not anchors_by_pair(evidence, peer) or peer.reliability < 0.65:
            continue
        matches = SequenceMatcher(None, body, peer.letters, autojunk=False).get_matching_blocks()
        count = sum(overlap(a, b, m.a, m.a + m.size) for m in matches)
        if count >= max(4, 0.79 * len(fragment)):
            return True
    return False


def bridge(case, extended, observations, guide, at_start, clean):
    """There must be a credible full utterance, plus an independently
    aligned token seam. No borrowed text or timestamps outside the slot.
    """
    sense, raw, haas = observations
    options = independent_sets(extended, sense, raw, haas, clean)
    if not any(x.label == "sense" for x in options):
        return
    joint = matched_reading(extended, options, clean)
    if not joint:
        return
    cut = locate(haas, extended.left, guide)
    if cut is None:
        return
    keep = haas[cut:] if at_start else haas[:cut]
    words = "".join(row[1] for row in keep).strip()
    if not valid(words, clean) or len(key(words)) < 5:
        return
    if not (key(joint[2]).endswith(key(words)) if at_start else key(joint[2]).startswith(key(words))):
        return
    if not covered_words(joint[2], words, options, at_start):
        return
    units = [(extended.left + t - 0.16, p) for t, s, p in keep if key(s)]
    if len(units) < 2 or sum(p for _, p in units) / len(units) < 0.81:
        return
    a, b = units[0][0], units[-1][0]
    if a < case.onset - 0.45 or b > case.offset + 0.45 or b - a < case.seconds * 0.38:
        return
    start = max(case.onset, a - 0.24)
    end = min(case.offset, b + 0.30)
    if end - start < 0.48 or len(key(words)) > 10 * (end - start) + 3:
        return
    return [round(start, 3), round(end, 3), words]


def replace_fragments(case, frame, rows):
    if not frame or frame[1] <= frame[0] or len(key(frame[2])) < 7:
        return
    chosen = key(count_key(frame[2]))
    old_indices = []
    words = ""
    a, b = frame[:2]
    for i, (x, y, s) in enumerate(rows):
        touched = overlap(x, y, case.onset, case.offset)
        if not touched:
            if 0 < min(abs(x - b), abs(y - a)) < 1.25 and (chosen in key(s) or ratio(key(s), chosen) > 0.83):
                return
            continue
        if x < case.left - 0.09 or y > case.right + 0.09 or touched < 0.6 * (y - x):
            return
        if old_indices and rows[old_indices[-1]][1] > x:
            return
        old_indices.append(i)
        words += s
        a = min(x, a)
        b = max(y, b)
    if any(overlap(a, b, x, y) > 0 for i, (x, y, s) in enumerate(rows) if i not in old_indices):
        return
    if old_indices:
        original = key(count_key(words))
        if len(old_indices) > 4 or len(original) < 3 or len(original) > len(chosen) - 2:
            return
        if fragile(count_key(words)) != fragile(count_key(frame[2])):
            return
        if confirm_numbers(count_key(words)) != confirm_numbers(count_key(frame[2])):
            return
        from difflib import SequenceMatcher

        matches = SequenceMatcher(None, original, chosen, autojunk=False).get_matching_blocks()
        ok = sum(k.size for k in matches)
        if ok < len(original) * 0.83 or len(original) - ok > 2:
            return
    return old_indices, [a, b, frame[2]]


def extend(view, c, lo, hi):
    starts = c.onset - lo < 0.10 and continuous(view, lo)
    ends = hi - c.offset < 0.10 and continuous(view, hi)
    if not starts and not ends:
        return
    if starts and ends:
        return
    t = lo if starts else hi
    if not view.origin <= t - EDGE < t + EDGE <= view.end:
        return
    begin, stop = t - EDGE, t + EDGE
    local = view.activity
    if not local.stable_voice(begin, stop) or local.changes(begin, stop):
        return
    f = local.frames(begin, stop)
    if not len(f) or not np.isfinite(f).all() or np.mean(f[:, 1]) > 0.10:
        return
    if local.step * np.count_nonzero(f[:, 1] > 0.53) > 0.12:
        return
    if starts:
        wider = replace(c, left=begin, onset=begin)
    else:
        wider = replace(c, right=stop, offset=stop)
    if wider.right - wider.left > 11.2:
        return
    return wider, t, starts


def complete(turns, rows):
    if len(turns) != len(rows) or len(rows) < 2 or not all(rows):
        return False
    previous = set()
    for i, (c, row) in enumerate(zip(turns, rows)):
        a, b, s = row
        if not c.onset - 0.00051 <= a < b <= c.offset + 0.00051:
            return False
        if i and rows[i - 1][1] > a:
            return False
        if repetition_count(s) >= 3 or is_outro(s):
            return False
        k = key(s)
        if any(ratio(k, t) > 0.85 for t in previous):
            return False
        previous.add(k)
    return sum(len(s) for s in previous) >= 16


def sound(clip):
    return len(clip) >= 400 and np.isfinite(clip).all() and np.max(abs(clip)) > 0.0005


def route(view, lo, hi, audio, source, level, independent, sense, quick, check, clean):
    """Decide before full decoding. Keep no new state outside this window."""
    check()
    if view is None:
        return
    spans = whisper_spans(view, lo, hi)
    check()
    if not spans:
        return
    cache = {}

    def observe(c):
        check()
        if c in cache:
            return cache[c]
        clip = c.clip(audio, view.origin)
        if not sound(clip):
            return
        check()
        other = sense(clip)
        check()
        aux = independent.decode(clip, 0.0, check)
        check()
        primary = []
        if worth_haas(c, other, aux, clean):
            primary = quick().decode(clip, 0.0, check)
            check()
        cache[c] = other, aux, primary
        return cache[c]

    def shared(c, wide, point, before):
        if source is None or level is None:
            return
        a = round((point - EDGE - view.origin) * RATE)
        b = round((point + EDGE - view.origin) * RATE)
        if not 0 <= a < b <= len(source):
            return
        local = observe(wide)
        if not local or not local[2]:
            return
        check()
        same_pcm = level(source[a:b])
        if not sound(same_pcm):
            return
        marks = quick().decode(same_pcm, 0.0, check)
        check()
        guide = boundary(marks, point)
        if guide:
            return bridge(c, wide, local, guide, before, clean)

    def decide(c):
        edge = extend(view, c, lo, hi)
        if edge:
            joined = shared(c, *edge)
            if joined:
                return joined
        readings = observe(c)
        if not readings:
            return
        candidates = independent_sets(c, *readings, clean)
        if not any(x.label == "sense" for x in candidates):
            return
        return matched_reading(
            c,
            candidates,
            clean,
            starts=c.onset - lo < 0.10 and continuous(view, lo),
            ends=hi - c.offset < 0.10 and continuous(view, hi),
        )

    values = [decide(c) for c in spans]
    check()
    if complete(spans, values):
        return values
    # If the early result was incomplete we keep the full-pass safeguards.
    # Only matching, same-window, same-buffer hypotheses can be reused.
    view.soft_cache = {c: cache[c] for c in spans if c in cache}
    usable = [(c, row) for c, row in zip(spans, values) if row]
    if complete([c for c, _ in usable], [row for _, row in usable]):
        view.soft_candidates = tuple(usable)


def repairs(view, rows):
    proposals = getattr(view, "soft_candidates", ())
    events = []
    for c, cue in proposals:
        result = replace_fragments(c, cue, rows)
        if result:
            indices, row = result
            rows = apply(rows, indices, row)
            events.append(("reread" if indices else "fill", *row[:2]))
    return rows, events
