"""Audio evidence matched in time, without a language model or a script.

All candidate words come from a decoder. A decoder run on five shifted
windows still has just one vote. This module does not know the media name,
its duration, the target language, or the user's glossary.
"""

from __future__ import annotations
from dataclasses import dataclass
from functools import lru_cache
from statistics import median
from difflib import SequenceMatcher
from math import isfinite
import re
from contextual import canonical, is_outro, repetition_count


def key(text):
    s = canonical(text)
    return "".join(chr(ord(ch) - 96) if "ァ" <= ch <= "ヶ" else ch for ch in s)


def noise(text):
    # Keep real yes/no answers. A small isolated interjection is not a loop.
    return bool(re.fullmatch(r"[あぁえぇおぉはぁふうぅひぃっー]+", key(text)))


def stem(text):
    return key(re.sub(r"^(?:[ぁあえぇうぅおぉぁっー]{1,4}[、。・, ]+)+", "", text))


def meaningful(s):
    if not s or is_outro(s) or noise(s):
        return False
    if len(s) > 42 or repetition_count(s) >= 3:
        return False
    return not re.fullmatch(
        r"(?:うん|あっ|はい|ん|もう|ね|よ|か|です|だよ|の|な|ほら|あの|えっと)+", key(s)
    )


def fragile(s):
    return re.findall(
        r"[0-9]+|[〇零一二三四五六七八九十百千万億]+(?=[年月日分秒人度円本冊時歳回枚階匹杯個名番台足])|"
        r"私|ぼく|僕|俺|君|あんた|貴方|あなた|おまえ|お前|彼女?|誰|自分|"
        r"ません|ではない|じゃない|なかった|なくて|ない|いけません|いや|やだ|駄目|だめ|違う|やめて|嫌だ",
        key(s),
    )


def ratio(a, b):
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


@dataclass(frozen=True)
class Point:
    t: float
    text: str
    p: float
    anchored: bool = True


@dataclass(frozen=True)
class Reading:
    engine: str
    window: float
    units: tuple

    @property
    def text(self):
        return "".join(u.text for u in self.units)

    @property
    def k(self):
        return key(self.text)

    @property
    def t0(self):
        return self.units[0].t

    @property
    def t1(self):
        return self.units[-1].t

    @property
    def score(self):
        anchored = [x.p for x in self.units if x.anchored]
        return sum(anchored) / len(anchored) if anchored else 0.0

    def span(self, a, b):
        return Reading(self.engine, self.window, self.units[a:b])


_ACTOR_CASE = re.compile(
    r"(私|ぼく|僕|俺|君|あんた|貴方|あなた|おまえ|お前|彼女?|誰|自分)(?:たち|達|ら)?(が|に|を|から|へ)"
)


def protected_mismatch(a, b):
    """Check distinctions which character overlap alone cannot establish."""
    from hushed import confirm_numbers

    if confirm_numbers(a) != confirm_numbers(b):
        return True
    u, v = key(a), key(b)
    if u == v:
        return False
    # A literary negative can be just one or two characters longer than
    # the positive form. Leave the disputed ending to the full decoder.
    if u.endswith("ぬ") != v.endswith("ぬ"):
        return True
    x, y = _ACTOR_CASE.findall(u), _ACTOR_CASE.findall(v)
    return bool(x and y and x != y and [p for p, _ in x] == [p for p, _ in y])


def numeric_units(raw):
    """Preserve a sign or separator carried by a punctuation-only token.

    Attach it to the following digit without adding a time anchor.
    A sentence stop, or a sign separated by a pause, cannot join words.
    """
    import unicodedata

    out = []
    pending = None
    for t, s, p in raw:
        value = str(s).strip()
        if pending and value and value[0].isdecimal() and 0 <= t - pending[0] <= .54:
            s = pending[1] + value
            p = min(p, pending[2])
        pending = None
        if value in ("+", "-", "−", ".", ",", "/", ":","＋", "－", "．", "，", "／", "："):
            symbol = unicodedata.normalize("NFKC", value)
            if symbol in "+-−" or (out and str(out[-1][1]).rstrip()[-1:].isdecimal()
                                    and 0 <= t - out[-1][0] <= .54):
                pending = (t, value, p)
                continue
        out.append((t, s, p))
    return out


def tokens(engine, raw, left, right):
    """Discard edge-only readings. Zipformer sometimes places the first
    character at sample zero and the last in right padding. Keep their text
    as context only. They cannot supply a timestamp or prove speech.
    """
    data = [
        (t, str(s).strip(), p)
        for t, s, p in numeric_units((t, s, p) for t, s, p in raw
                                     if s and isfinite(t) and isfinite(p) and 0 <= p <= 1
                                     and left - 1.2 <= t <= right + 1.2)
        if key(s)
    ]
    if any(y[0] < x[0] for x, y in zip(data, data[1:])):
        return ()
    valid = [i for i, (t, s, p) in enumerate(data) if left - 0.035 <= t < right + 0.04]
    if not valid:
        return ()
    if engine == "reazon":
        a, b = valid[0], valid[-1]
        # A model may emit several characters in padding, especially at
        # the start of a fluent six-second phrase. They have no acoustic
        # timestamps, but this cannot invalidate later, separate words.
        # Keep at most the adjacent context unit on each edge. Discard
        # all further padding rather than pinning it to the cut.
        if a > 1 or len(data) - b > 2:
            start = max(0, a - 1)
            data = data[start : b + 2]
            a, b = a - start, b - start
        durations = [
            y[0] - x[0] for x, y in zip(data[a:b], data[a + 1 : b + 1]) if 0.05 <= y[0] - x[0] < 0.32
        ]
        dt = median(durations) if durations else 0.13
    else:
        a, b = valid[0], valid[-1]
        dt = 0.08
    out = []
    for i, (t, s, p) in enumerate(data):
        if i < a:
            t = data[a][0] - dt * (a - i)
        if i > b:
            t = data[b][0] + dt * (i - b)
        out.append(Point(round(min(right, max(left, t)), 3), s, p, a <= i <= b))
    return tuple(out)


def parts(engine, raw, left, right):
    current = []
    for x in tokens(engine, raw, left, right):
        if current and (x.t - current[-1].t > 0.54 or x.t - current[0].t > 5.8):
            yield Reading(engine, left, tuple(current))
            current = []
        current.append(x)
    if current:
        yield Reading(engine, left, tuple(current))


def focus(reading, a, b, margin=0.10):
    items = tuple(x for x in reading.units if a - margin <= x.t <= b + margin)
    if not items or not any(u.anchored for u in items):
        return None
    return Reading(reading.engine, reading.window, items)


@dataclass(frozen=True)
class Pair:
    left: Reading
    right: Reading
    hits: int
    score: float
    overlap: float

    def best(self):
        # The selected string is always a contiguous slice of a reading.
        # Avoid a clipped CTC onset if two readings share an intact ending.
        return max(
            (self.left, self.right),
            key=lambda r: (
                r.score + 0.015 * min(10, len(r.k)) - 0.025 * sum(not u.anchored for u in r.units),
                r.engine,
                r.text,
            ),
        )


@lru_cache(1)
def readings_index():
    """Unicode kJapanese, used only to weigh a local spelling difference.

    The dictionary never proposes words. Do not equate different kanji,
    even when they have a common pronunciation.
    """
    from pathlib import Path

    try:
        text = Path(__file__).with_name("kana.txt").read_text(encoding="utf-8")
        return {c: tuple(items) for c, *items in (line.split() for line in text.splitlines())}
    except (OSError, UnicodeError, ValueError):
        return {}


UNVOICE = str.maketrans(
    "がぎぐげござじずぜぞだぢづでどばびぶべぼ", "かきくけこさしすせそたちつてとはひふへほ"
)


# Okurigana change even though the preceding kanji is pronounced the
# same. Only license a stem when the very next kana fits an inflection
# of the dictionary entry. Never turn this into a transcript generator.
_INFLECTIONS = {
    "む": "まみめもん",
    "ぶ": "ばびべぼん",
    "ぬ": "なにねのん",
    "す": "さしせそ",
    "く": "かきけこい",
    "ぐ": "がぎげごい",
    "う": "わいえおっ",
    "つ": "たちてとっ",
    "る": "らりれろっ",
    "い": "くかけさ",
}


def inflected(stem, right, allowed):
    if not right:
        return False
    for word in allowed:
        if len(word) < 2 or not word.startswith(stem):
            continue
        for n in range(min(4, len(right) + 1)):
            base = stem + right[:n]
            if base != word[:-1] or len(right) <= n:
                continue
            if right[n] in _INFLECTIONS.get(word[-1], ""):
                return True
            if word.endswith("る") and right[n] in "たてまなよられさ":
                return True
    return False


def local_reading(kanji, kana, right, compound):
    if len(kanji) != 1 or not "\u3400" <= kanji <= "\u9fff":
        return False
    if not re.fullmatch(r"[ぁ-ゖー]{1,4}", kana):
        return False
    allowed = readings_index().get(kanji, ())
    options = [kana]
    if compound:
        soft = kana[0].translate(UNVOICE) + kana[1:]
        if soft != kana:
            options.append(soft)
    for s in options:
        if s in allowed or inflected(s, right, allowed):
            return True
        for n in range(1, min(len(right), 4) + 1):
            if s + right[:n] in allowed:
                return True
    return False


def spelling_support(a, b, common):
    # Give partial credit between two literal anchors. Never extend a
    # boundary, change a name or supply the minimum literal match count.
    if len(common) < 4:
        return 0.0
    credit = 0.0
    for (i, j), (k, l) in zip(common, common[1:]):
        if min(k - i, l - j) != 2 or max(k - i, l - j) > 5:
            continue
        if abs(a[i + 1][1] - b[j + 1][1]) > 0.38:
            continue
        x = "".join(t[0] for t in a[i + 1 : k])
        y = "".join(t[0] for t in b[j + 1 : l])
        suffix = ""
        for p, q in zip(a[k : k + 4], b[l : l + 4]):
            if p[0] != q[0] or abs(p[1] - q[1]) > 0.45:
                break
            suffix += p[0]
        compound = a[i][0] in "んっ" or "\u3400" <= a[i][0] <= "\u9fff"
        if local_reading(x, y, suffix, compound) or local_reading(y, x, suffix, compound):
            credit += 0.68 * max(len(x), len(y))
    return min(credit, 1.4)


def trim_weak_lead(r):
    """A low-probability trailing particle from the preceding turn can be
    captured at the start of a shared answer. Require two clear lexical
    anchors after it. Never strip a person, a negation or a number.
    """
    if len(r.units) < 3:
        return r
    first, second, *tail = r.units
    if first.p >= 0.60 or key(first.text) not in ("よ", "ね", "も", "の", "が", "は", "を"):
        return r
    if second.t - first.t < 0.22 or not second.anchored or not tail[0].anchored:
        return r
    if min(second.p, tail[0].p) < 0.80 or not re.match("[一-龯]", second.text):
        return r
    return r.span(1, len(r.units))


def core_phrase(reading, other, raw):
    # A repeated attention call is unreliable at a clipped edge. When the
    # two decoders disagree on how many times it was spoken, prefer the
    # common intact answer. Keep any call that was already transcribed.
    r = reading
    for call in ("ほら", "まあ", "あの", "えっと", "ああ", "ねえ"):
        if not r.k.startswith(call) or raw.startswith(call):
            continue
        if not other.k.startswith(call) or other.k.startswith(call * 2) == r.k.startswith(call * 2):
            continue
        k = 0
        while r.k.startswith(call, k):
            k += len(call)
        if len(r.k) - k < 4:
            continue
        offset = 0
        for i, unit in enumerate(r.units):
            offset += len(key(unit.text))
            if offset == k:
                return r.span(i + 1, len(r.units))
    return r


def aligned(u, v):
    """Align timed tokens by spelling. Trim unsupported prefixes/suffixes.

    Requiring common first and last aligned characters avoids accepting a
    fluent continuation on the strength of a short shared phrase.
    """
    if u.engine == v.engine or max(u.t0, v.t0) - min(u.t1, v.t1) > 0.28 or min(len(u.k), len(v.k)) < 2:
        return None

    def flatten(r):
        return [(c, x.t, i) for i, x in enumerate(r.units) for c in key(x.text)]

    a, b = flatten(u), flatten(v)
    # A text-only LCS can attach a second occurrence to the first. Reward
    # nearby peaks so repetitions are matched to the correct audio.
    if max(len(a), len(b)) > 96:
        return None
    prior = [0.0] * (len(b) + 1)
    path = [None]
    for i, x in enumerate(a):
        col = [0.0]
        step = bytearray(len(b) + 1)
        for j, y in enumerate(b, 1):
            val = prior[j]
            op = 1
            if col[-1] > val:
                val, op = col[-1], 2
            dt = abs(x[1] - y[1])
            if x[0] == y[0] and dt <= 0.52 and prior[j - 1] + 1.0 - dt > val:
                val, op = prior[j - 1] + 1.0 - dt, 3
            col.append(val)
            step[j] = op
        prior = col
        path.append(step)
    i, j = len(a), len(b)
    common = []
    while i and j:
        op = path[i][j]
        if op == 3:
            common.append((i - 1, j - 1))
        i -= int(op != 2)
        j -= int(op != 1)
    common.reverse()
    if len(common) < 2:
        return None
    # Reject chance matches separated by a long, unsupported interior.
    xa, xb = common[0]
    ya, yb = common[-1]
    p = u.span(a[xa][2], a[ya][2] + 1)
    q = v.span(b[xb][2], b[yb][2] + 1)
    if len(common) > 2:
        pl, ql = trim_weak_lead(p), trim_weak_lead(q)
        if (
            pl != p
            and ql != q
            and a[common[1][0]][2] == a[xa][2] + 1
            and b[common[1][1]][2] == b[xb][2] + 1
        ):
            p, q = pl, ql
            common = common[1:]
            xa, xb = common[0]
    matched = len(common)
    literal = matched / max(len(p.k), len(q.k))
    if literal < 0.65:
        return None
    credit = spelling_support(a, b, common) if literal < 0.90 else 0.0
    coverage = min(1.0, (matched + credit) / max(len(p.k), len(q.k)))
    if coverage < 0.70 or (matched <= 3 and min(len(p.k), len(q.k)) != matched):
        return None
    anchored = sum(pnt.anchored for pnt in p.units), sum(pnt.anchored for pnt in q.units)
    if min(anchored) < 1:
        return None
    # Timed support must occur on BOTH sides of the alignment. No
    # recovery from two matching predictions located only in padding.
    real = sum(u.units[a[i][2]].anchored and v.units[b[j][2]].anchored for i, j in common)
    if real < min(2, matched) or matched > 5 and real < matched * 0.55:
        return None
    if any(start > 0 and key(reading.text)[:1] in "らっをゃゅょ" for start, reading in ((xa, p), (xb, q))):
        return None
    deltas = [abs(a[i][1] - b[j][1]) for i, j in common]
    if median(deltas) > 0.32:
        # A sustained relative lead is common between a transducer and
        # a CTC model. Accept a coherent shift only for an intact longer
        # phrase with independent peaks; never relax timing on a reply.
        signed = [a[i][1] - b[j][1] for i, j in common]
        offset = median(signed)
        overlap = max(0.0, min(p.t1, q.t1) - max(p.t0, q.t0))
        if (
            p.k != q.k
            or matched < 5
            or real < 4
            or min(p.score, q.score) < 0.78
            or overlap < 0.65
            or overlap < 0.55 * max(p.t1 - p.t0, q.t1 - q.t0)
            or len(set(p.k)) < 4
            or median(abs(t - offset) for t in signed) > 0.115
        ):
            return None
    if not complete_sense(u, p) or not complete_sense(v, q):
        return None
    score = min(p.score, q.score) * 0.4 + max(p.score, q.score) * 0.6
    return Pair(p, q, matched, score, coverage)


def complete_sense(original, trim):
    """Refuse to take just the positive part of a negative statement, or
    the words after a discarded person, date, amount or speaker marker.
    """
    if fragile(original.k) != fragile(trim.k):
        return False
    if is_outro(original.text):
        return False
    if original.t1 > trim.t1 and original.k.startswith(trim.k):
        tail = original.k[len(trim.k) :]
        if re.match(
            r"^(?:ず|ぬ|ませ|な[いかけ]|ない|ません|たくな|だめ|じゃな|はな|くない|ませんでした)", tail
        ):
            return False
    return True


def lexical_conflict(a, b):
    # A shared ending cannot settle a disagreement between two different
    # content words written in kanji. Readings may explain kana vs kanji.
    if a == b:
        return False
    seq = SequenceMatcher(None, a, b, autojunk=False)
    for op, i, j, k, l in seq.get_opcodes():
        if op == "equal":
            continue
        x, y = a[i:j], b[k:l]
        if not re.search("[一-龯]", x + y):
            continue
        if not x or not y:
            return True
        right = ""
        for c, d in zip(a[j : j + 4], b[l : l + 4]):
            if c != d:
                break
            right += c
        compound = i > 0 and (a[i - 1] in "んっ" or "一" <= a[i - 1] <= "龯")
        if not (local_reading(x, y, right, compound) or local_reading(y, x, right, compound)):
            return True
    return False


def vowel_repair(raw, pair):
    """Recover a short, stretched kana word. Match its audible frame
    first and last. Both independent decoders must supply the same form.
    """
    x, y = pair.left, pair.right
    if x.k != y.k or pair.hits < 4 or pair.score < 0.81:
        return False
    if not re.fullmatch(r"[ぁ-ゖ]{1,3}ー+[ぁ-ゖ]{1,3}", raw):
        return False
    if not re.fullmatch(r"[ぁ-ゖ]{4,7}", x.k):
        return False
    first, last = re.split("ー+", raw)
    return (
        x.k.startswith(first)
        and (x.k.endswith(last) or x.k[-1] in "いうぅー" and x.k[:-1].endswith(last))
        and min(sum(u.anchored for u in w.units) for w in (x, y)) >= 3
    )


def compatible(pair):
    p, q = pair.left, pair.right
    if min(p.score, q.score) < 0.51 or pair.score < 0.695:
        return False
    if not meaningful(p.text) or not meaningful(q.text):
        return False
    if fragile(p.k) != fragile(q.k) or protected_mismatch(p.text, q.text) or lexical_conflict(p.k, q.k):
        return False
    if pair.hits <= 3:
        if p.k != q.k or pair.score < 0.82:
            return False
        if any(not any(u.anchored and len(key(u.text)) >= 1 for u in r.units) for r in (p, q)):
            return False
        if (
            not re.search("[一-龯]", p.k)
            and len(p.k) < 3
            and p.k
            not in ("いや", "やだ", "だめ", "まだ", "だれ", "どこ", "なに", "いい", "いえ", "ここ", "そう")
        ):
            return False
    return True


def repeated(rows, i):
    row = rows[i]
    k = stem(row[2])
    if len(k) < 2 or k.isdecimal():
        return False
    near = [x for x in rows if row[0] - 8.0 < x[0] < row[0] + 8.0]
    return sum(stem(x[2]) == k for x in near) >= 3


def supported(text, a, b, readings):
    s = stem(text)
    if not s:
        return False
    for reading in readings:
        part = focus(reading, a, b, 0.24)
        if part is not None and s in part.k and part.score > 0.60:
            return True
    return False


def safe_interval(rows, a, b, lo, hi):
    a, b = round(max(a, lo), 3), round(min(b, hi), 3)
    if b - a < 0.24 or any(x < b and y > a for x, y, _ in rows):
        return None
    return a, b


def anchor_pair(pair):
    # Choose the CTC or calibrated stream as the clock. RNN-T padding
    # emissions must never move a line into another speaker's pause.
    stable = next((p for p in (pair.left, pair.right) if p.engine == "sense"), None)
    if stable is None:
        stable = next((p for p in (pair.left, pair.right) if p.engine != "reazon"), pair.left)
    centre = [u.t for u in stable.units if u.anchored]
    return min(centre), max(centre)


def pairings(readings):
    for i, u in enumerate(readings):
        if len(u.k) < 2 or u.score < 0.35:
            continue
        for v in readings[i + 1 :]:
            if u.engine == v.engine or u.t0 - v.t1 > 0.28 or v.t0 - u.t1 > 0.28:
                continue
            pair = aligned(u, v)
            if pair and compatible(pair):
                yield pair


def strength(pair):
    a, b = anchor_pair(pair)
    return (pair.hits + 0.9 * pair.score + 0.35 * pair.overlap, -a, b, pair.best().text)


def candidate_at(row, readings):
    a, b, text = row
    raw = key(text)
    if len(raw) < 3:
        return
    candidates = []
    for r in readings:
        if r.t1 < a - 0.09 or r.t0 > b + 0.09:
            continue
        local = focus(r, a, b, 0.16 if "ー" in raw else 0.05)
        if local is not None and local.score >= 0.48:
            candidates.append(local)
    for pair in sorted(pairings(candidates), key=strength, reverse=True):
        p = pair.best()
        p = core_phrase(p, pair.right if p == pair.left else pair.left, raw)
        if p.k == raw or p.k in raw:
            return
        if pair.hits < 4 or pair.score < 0.79 or pair.overlap < 0.78:
            continue
        if "haas" in (pair.left.engine, pair.right.engine):
            # Extra crops may include an adjacent answer or an echo. A
            # second vote cannot justify a new repetitive preamble.
            from phrasing import sensitive

            if sensitive(raw) != sensitive(p.k):
                continue
            intro = p.k[:-len(raw)] if p.k.endswith(raw) else ""
            if intro and (len(intro) >= 4 or re.fullmatch(r"(.{1,4})\1+",intro)):
                continue
        # A single shared particle cannot justify replacing someone else's
        # speech, changing polarity, deleting a number or changing a person.
        if fragile(raw) != fragile(p.k) or protected_mismatch(text, p.text):
            continue
        if len(raw) >= 3 and not vowel_repair(raw, pair):
            matches = SequenceMatcher(None, raw, p.k, autojunk=False)
            if matches.find_longest_match().size < min(3, len(raw)):
                continue
            if matches.ratio() < 0.42 or len(p.k) < len(raw) - 1:
                continue
        if len(p.k) > max(6, (b - a) * 11) or len(p.k) > len(raw) + 9:
            continue
        if len(raw) > 3 and p.k.startswith(raw) and len(p.k) == len(raw) + 1:
            continue
        if any(r.k in (raw, stem(text)) and r.score >= 0.70 for r in candidates):
            return
        if p.k.endswith(("の", "が", "に", "は", "を", "と", "で", "っ")) and not raw.endswith(p.k[-1]):
            continue
        if re.search(r"[?？]$", text) and not re.search(r"[？?]$", p.text):
            punct = "？"
        elif re.search(r"[!！]$", text) and not re.search(r"[！!]$", p.text):
            punct = "！"
        else:
            punct = ""
        return [a, b, p.text + punct], pair


_GUARDED = set(
    "一二三四五六七八九十百千万億零時分半年円歳回個名番枚月日人私僕俺君彼貴誰自男女父母兄姉弟妹夫婦彼嫌駄否不無未違禁止断"
)
_KANJI = re.compile("[一-龯]")


def narrow_changes(s):
    """Map filtered characters to source text offsets, preserving punctuation."""
    chars = []
    for i, c in enumerate(s):
        k = key(c)
        if len(k) > 1:
            return None
        if k:
            chars.append((i, k))
    return chars if "".join(t for _, t in chars) == key(s) else None


def flank(s, t, i, j, d):
    count = 0
    while count < 10:
        i += d
        j += d
        if not (0 <= i < len(s) and 0 <= j < len(t)) or s[i] != t[j]:
            break
        count += 1
    return count


def local_substitution(row, readings):
    """Repair one interior spelling at a time between literal anchors.

    Direct local consensus can be strong even when the two decoders split
    the utterance differently. Each acoustic family has one vote, requiring
    its own timestamp. Exclude homophones, quantities, honorifics and roles.
    """
    a, b, text = row
    raw = key(text)
    if not 6 <= len(raw) <= 64 or b - a < 0.65 or not meaningful(text):
        return
    positions = narrow_changes(text)
    if not positions:
        return
    index = readings_index()

    def allowed(c):
        return c in index and c not in _GUARDED and _KANJI.fullmatch(c)

    focus_positions = [
        i
        for i, c in enumerate(raw)
        if allowed(c) and not re.match("^.{0,2}(さん|ちゃん|さま|様|氏|先生|君)", raw[i + 1 :])
    ]
    if not focus_positions:
        return
    votes = {}
    accepts = set()
    for r in readings:
        if r.engine not in ("sense", "reazon") or r.t1 < a or r.t0 > b or r.score < 0.60:
            continue
        if len(r.k) < 5 or is_outro(r.text):
            continue
        alt = r.k
        if raw in alt:
            return
        units = [u for u in r.units for _ in key(u.text)]
        if len(units) != len(alt):
            continue
        for j, c in enumerate(alt):
            u = units[j]
            if not (u.anchored and allowed(c) and a - 0.08 <= u.t <= b + 0.13):
                continue
            for i in focus_positions:
                estimate = a + (b - a) * (i + 0.5) / len(raw)
                if abs(estimate - u.t) > min(1.2, 0.43 + (b - a) * 0.20):
                    continue
                left = flank(raw, alt, i, j, -1)
                right = flank(raw, alt, i, j, 1)
                if c == raw[i]:
                    if left + right >= 2 and u.p >= 0.60:
                        accepts.add(i)
                    continue
                if left + right < 4 or u.p < 0.30:
                    continue
                if set(index[raw[i]]).intersection(index[c]):
                    continue
                # Avoid attaching a short repeated answer at a different time.
                if raw.count(raw[i - left : i + right + 1]) != 1:
                    continue
                cell = votes.setdefault((i, c), {"sense": [], "reazon": []})
                cell[r.engine].append((u.t, u.p, left, right, r.window))
    choices = {}
    for (i, c), cell in votes.items():
        if i in accepts:
            continue
        for t, p, l, r, _ in cell["reazon"]:
            for v, q, h, k, _ in cell["sense"]:
                if abs(t - v) > 0.44 or p + q < 1.40:
                    continue
                if not (max(l, h) and max(r, k)) and min(l + r, h + k) < 6:
                    continue
                if min(p, q) < 0.56:
                    # A second crop may corroborate a weak peak but can
                    # never replace the other decoder's vote.
                    weak = cell["sense" if q < p else "reazon"]
                    if max(p, q) < 0.86 or len({w for z, _, _, _, w in weak if abs(z - t) < 0.32}) < 2:
                        continue
                choices.setdefault(i, set()).add(c)
    output = list(text)
    last = -8
    for i, options in sorted(choices.items()):
        if i - last < 4 or len(options) != 1:
            continue
        output[positions[i][0]] = next(iter(options))
        last = i
    new = "".join(output)
    if new != text and fragile(new) == fragile(text) and meaningful(new) and not is_outro(new):
        return [a, b, new]


def boundary_readings(a, b, t, readings):
    """Reunite the two adjacent fragments of one CTC run for inspection.

    A .54 s acoustic break can split the evidence itself. Never bridge
    separate windows, engines, unanchored ends, or a discarded word.
    """
    runs = {}
    for r in readings:
        if r.engine not in ("sense", "stream", "whisper"):
            continue
        if r.t0 < t < r.t1:
            yield r
            continue
        if r.t1 < a - 0.1 or r.t0 > b + 0.1:
            continue
        runs.setdefault((r.engine, r.window), []).append(r)
    for group in runs.values():
        group.sort(key=lambda r: r.t0)
        for lhs, rhs in zip(group, group[1:]):
            if not lhs.t1 < t < rhs.t0 or rhs.t0 - lhs.t1 > 1.04:
                continue
            if min(lhs.score, rhs.score, lhs.units[-1].p, rhs.units[0].p) < 0.70:
                continue
            if not lhs.units[-1].anchored or not rhs.units[0].anchored:
                continue
            if len(lhs.k) < 2 or len(rhs.k) < 2:
                continue
            yield Reading(lhs.engine, lhs.window, lhs.units + rhs.units)


def cut_dialogue(row, changes, readings):
    """Split a real speaker change only when time-aligned lexical evidence
    supplies a boundary. Keep identity labels out of the text."""
    a, b, text = row
    raw = key(text)
    if len(raw) < 4 or b - a < 0.7:
        return [row]
    for t in changes:
        if t - a < 0.32 or b - t < 0.32:
            continue
        for r in boundary_readings(a, b, t, readings):
            p = focus(r, a, b, 0.10)
            if not p or p.score < 0.65:
                continue
            left = [u for u in p.units if u.t < t]
            right = [u for u in p.units if u.t >= t]
            if not left or not right:
                continue
            if not left[-1].anchored or not right[0].anchored:
                continue
            if t - left[-1].t > 0.62 or right[0].t - t > 0.62:
                continue
            if min(left[-1].p, right[0].p) < 0.46:
                continue
            l = "".join(key(u.text) for u in left)
            s = "".join(key(u.text) for u in right)
            if len(l) < 2 or len(s) < 1:
                continue
            index = raw.find(l[-3:] + s[:3])
            if index < 0 or raw.count(l[-3:] + s[:3]) != 1:
                continue
            n = index + min(3, len(l))
            if n < 2 or n >= len(raw):
                continue
            j = next((k for k in range(1, len(text)) if len(key(text[:k])) == n), 0)
            if not j:
                continue
            while j < len(text) and text[j] in " 。、!！?？.,":
                j += 1
            prior = text[:j].strip()
            nxt = text[j:].strip()
            if not key(prior) or not key(nxt):
                continue
            if not re.search(
                r"[?？!！。]$|(?:ます|です|だよ|だね|だろ|よね|ない|の|か|はい|うん|そう|いや|いいえ)$",
                prior,
            ):
                continue
            if nxt[0] in "っゃゅょぁぃぅぇぉーを" or re.fullmatch(r"[ねよさかのとでがん]+", key(nxt)):
                continue
            if right[0].t - left[-1].t < 0.12 and not re.search(r"[?？!！。]$", prior):
                continue
            if right[0].t - left[-1].t > 0.54 and not (
                re.search(r"[?？!！。]$|(?:ます|です|だよ|だね|よね|はい|うん|いいえ)$", prior)
                or re.match(r"^(?:はい|うん|いや|いいえ|そうです|違う)", nxt)
            ):
                continue
            t = round(t, 3)
            return [[a, t, prior], [t, b, nxt]]
    return [row]


def matching_readings(row, readings):
    a, b, text = row[:3]
    for reading in readings:
        if reading.t0 > b + 0.22 or reading.t1 < a - 0.20:
            continue
        scoped = focus(reading, a, b, 0.16)
        if scoped is not None and scoped.score > 0.48:
            yield scoped


def affinity(s, t):
    """A cue may occupy a small interior part of a longer observation."""
    a, b = stem(s), key(t)
    if not a or not b:
        return 0.0
    if a in b:
        return 1.0
    if b in a and len(b) >= 3:
        return len(b) / len(a)
    return ratio(a, b)


def questionable(row, readings, activity):
    # A disagreement isn't enough to change or hide a subtitle. This test
    # is only for deciding whether the cue may teach its neighbours.
    a, b, text = row[:3]
    raw = stem(text)
    if len(raw) < 4 or not meaningful(text) or b - a < 0.52:
        return False
    others = list(matching_readings(row, readings))
    if any(affinity(text, p.text) >= 0.68 for p in others):
        return False
    evidence = {
        v.engine for v in others if len(v.k) >= 3 and v.score >= 0.56 and affinity(text, v.text) < 0.54
    }
    if len(evidence) > 1:
        return True
    if not evidence:
        return False
    active, overlap, _, _ = activity.stats(a, b)
    if active < 0.52:
        return False
    if overlap > 0.30 and any(len(u.k) >= len(raw) * 0.5 and u.score >= 0.63 for u in others):
        return True
    # An unfinished, unsupported kana run is a poor source of person
    # names, especially in mixed speech. Never remove it just for this.
    return bool(
        re.fullmatch("[ぁ-ゖー]{6,}(?:に|は|が|を|で|と|の)", raw)
        and max((affinity(text, v.text) for v in others), default=0.0) < 0.42
    )


def competing(row, readings):
    a, b, text = row
    raw = key(text)
    return any(
        len(r.k) >= 3 and r.score > 0.58 and ratio(r.k, raw) < 0.50 and min(r.t1, b) - max(r.t0, a) > 0.12
        for r in readings
    )


def remove_echoes(rows, readings):
    kept = []
    for i, (a, b, s) in enumerate(rows):
        nearby = [row for row in rows if row[0] < b + 5 and row[1] > a - 5]
        unvoiced = sum(noise(v[2]) for v in nearby)
        if noise(s) and unvoiced >= 3 and not re.search(r"[？?]", s):
            continue
        if unvoiced >= 2 and repeated(rows, i) and not supported(s, a, b, readings) and meaningful(stem(s)):
            # Reject only an uncorroborated cluster contaminated with
            # vocalisations, never independently supported repeated replies.
            if any(competing(v, readings) for v in nearby if stem(v[2]) == stem(s)):
                continue
        kept.append([a, b, s])
    return kept


def gap_proposals(rows, readings, lo, hi, activity):
    """Propose additional cues without moving, shortening or joining others."""
    for pair in sorted(pairings(readings), key=strength, reverse=True):
        best = pair.best()
        f, l = anchor_pair(pair)
        if not lo <= f <= l < hi:
            continue
        if f == l and len(best.k) > 2:
            continue
        if fragile(best.k) and (
            pair.left.k != pair.right.k
            or any(
                r.t0 <= l + 0.06 and r.t1 >= l + 0.13 and best.k in r.k and not r.k.endswith(best.k)
                for r in readings
            )
        ):
            continue
        if any(x <= l + 0.045 and y > f - 0.045 for x, y, _ in rows):
            continue
        if any(
            x <= l + 0.74
            and y >= f - 0.74
            and (best.k in key(t) or (len(key(t)) >= 2 and key(t) in best.k))
            for x, y, t in rows
        ):
            continue
        # A shared suffix on its own is not a reply to the previous line.
        if re.search(
            r"^[っーゃゅょぁぃぅぇぉをが]|(?:から|のに|けど|は|を|に|が|てると|だって|っていう|んで|じゃ|でしょか|っ)$",
            best.k,
        ):
            continue
        if len(best.k) <= 3 and (pair.hits < 2 or pair.score < 0.84 or len(set(best.k)) < 2):
            continue
        if len(best.k) > max(4, round((l - f + 0.35) * 11)):
            continue
        left = max([lo] + [y for x, y, _ in rows if y <= f])
        right = min([hi] + [x for x, y, _ in rows if x > l])
        a = max(left, f - 0.23)
        b = min(right, max(l + 0.26, a + 0.46))
        if b - a < 0.32:
            continue
        active, overlap, _, _ = activity.stats(a, b)
        if active < 0.56 or (overlap > 0.55 and pair.score < 0.86):
            continue
        span = safe_interval(rows, a, b, lo, hi)
        if not span:
            continue
        yield [*span, best.text], pair


def cut_words(segments, origin, lo, hi, *, inside=False):
    """Remember an isolated word before a long within-segment timing gap.

    Adjacent word objects, rather than the next subtitle, establish that
    the primary recognizer thought they were part of one sentence.
    """
    for seg in segments:
        words = getattr(seg, "words", None) or []
        for i, (x, y) in enumerate(zip(words, words[1:])):
            a = origin + x.start
            b = origin + x.end
            t = origin + y.start
            if b - a > 0.85 or b <= lo or b >= hi or not 0.85 <= t - b <= 4.0:
                continue
            if not inside and (a < lo or t < hi):
                continue
            a = max(lo, a)
            s = key(x.word or "")
            if not re.fullmatch("[一-龯]{1,2}", s) or fragile(s):
                continue
            if any(c in x.word for c in "？。！?!、"):
                continue
            rest = key("".join(k.word or "" for k in words[i + 1 : i + 5]))
            if len(rest) >= 2:
                yield round(a, 3), round(b, 3), s, round(t, 3), rest[:2]


def misplaced(row, edges, readings, voice):
    """An unvoiced orphan may be a prematurely aligned part of a later word.

    Require the same characters together *after* the cut and at the
    neighbouring word's acoustic time. Do not infer them from language.
    """
    a, b, s = row
    for left, right, part, t, tail in edges:
        if abs(left - a) > 0.08 or abs(right - b) > 0.08 or key(s) != part:
            continue
        if voice(a, b) > min(0.16, (b - a) * 0.42) or supported(s, a, b, readings):
            continue
        for reading in readings:
            if reading.engine != "sense" or reading.score < 0.54:
                continue
            if reading.t1 < t - 0.26 or reading.t0 > t + 0.12:
                continue
            phrase = part + tail
            for i, u in enumerate(reading.units):
                if not u.anchored or not t - 0.68 <= u.t <= t + 0.10 or u.p < 0.30:
                    continue
                after = reading.span(i, len(reading.units))
                if not after.k.startswith(phrase):
                    continue
                if len(after.units) >= 2 and abs(after.units[1].t - t) <= 0.36 and after.units[1].p >= 0.65:
                    return True
    return False


def shared_onset(observers, readings, part, tail, t):
    """A second decoder can resolve an ambiguous continuation.

    Only transfer time to a character already recognized inside its own
    phrase. Require the entire word and its following anchor in the TDT,
    and a distinct CTC spike for the misplaced word at that same time.
    """
    if not observers or len(part) != 1 or len(tail) < 2:
        return []
    candidates = []
    for r in observers:
        if r.engine != "haas" or r.score < 0.78 or r.k.count(part + tail) != 1:
            continue
        pos = r.k.index(part + tail)
        group = letters(r)[pos : pos + 3]
        if len(group) != 3 or any(not p.anchored or p.p < 0.78 for p in group):
            continue
        a, b, c = group
        if not (
            t - 0.58 <= a.t < t and 0 < b.t - a.t <= 0.40 and abs(b.t - t) <= 0.31 and c.t - b.t <= 0.34
        ):
            continue
        for q in readings:
            if q.engine != "sense" or len(q.units) < 2:
                continue
            for u in q.units:
                if (
                    key(u.text) == part
                    and u.anchored
                    and u.p >= 0.83
                    and t - 0.62 <= u.t < t
                    and abs(u.t - a.t) < 0.22
                ):
                    candidates.append(u.t)
    return candidates


def repair_orphans(rows, edges, readings, view, voice, hi, witness=()):
    # A primary phrase can start just before a long silence. Only restore
    # a word within its own phrase when a separate CTC peak locates it
    # again immediately before the next word. Never extend the subtitle
    # backwards over the silence or assume that an unvoiced word exists.
    fixed = []
    edits = []
    for row in rows:
        if not fixed:
            fixed.append(row)
            continue
        a, b, text = fixed[-1]
        next_start, next_end, next_text = row
        joined = False
        if 0.85 <= next_start - b <= 4.0 and b - a <= 0.85 and len(key(text)) <= 2:
            for edge in edges:
                l, r, part, t, tail = edge
                if (
                    t >= hi
                    or abs(next_start - t) > 0.10
                    or not key(next_text).startswith(tail)
                    or abs(l - a) > 0.08
                    or abs(r - b) > 0.08
                    or part != key(text)
                ):
                    continue
                if view.stats(a, b)[0] > 0.42 or next_end - t > 5.8:
                    continue
                hits = shared_onset(witness, readings, part, tail, t)
                if hits:
                    if (
                        voice(a, b) > min(0.16, (b - a) * 0.42)
                        or supported(text, a, b, readings)
                        or supported(text, a, b, witness)
                    ):
                        continue
                elif not misplaced(fixed[-1], [edge], readings, voice):
                    continue
                bundle = part + tail
                for reading in readings:
                    if reading.engine != "sense" or reading.score < 0.70:
                        continue
                    for i, u in enumerate(reading.units[:-1]):
                        if not u.anchored or u.p < 0.70 or not t - 0.62 <= u.t < t:
                            continue
                        if abs(reading.units[i + 1].t - t) > 0.27:
                            continue
                        if reading.span(i, len(reading.units)).k.startswith(bundle):
                            hits.append(u.t)
                if not hits or max(hits) - min(hits) > 0.27:
                    continue
                onset = round(max(b, median(hits) - 0.14), 3)
                if (
                    voice(onset, next_start + 0.18) < 0.128
                    or view.stats(onset, next_start + 0.22)[1] > 0.36
                    or view.changes(onset, next_start + 0.14)
                ):
                    continue
                if text != text.strip() or key(text) != text:
                    continue
                fixed[-1] = [onset, next_end, text + next_text]
                edits.append(("onset", a, onset))
                joined = True
                break
        if not joined:
            fixed.append(row)
    return fixed, edits


def letters(reading):
    """Character locations for a literal match, never a guessed pronunciation."""
    points = [u for u in reading.units for _ in key(u.text)]
    return points if len(points) == len(reading.k) else []


def recover_onset(row, prior, readings, activity, voice):
    """Recover one lost first mora of a repeated stem.

    Recognizers sometimes start a word one kana late, preserving only the
    second syllable plus a full repetition. Require the same *complete* word
    from independent families, a fresh voice onset and literal right context.
    No spelling table, guessed prefix or generic repeated-vowel restoration.
    """
    a, b, text = row
    s = key(text)
    if (
        a - prior < 0.54
        or b - a < 0.86
        or not 6 <= len(s) <= 44
        or text[:1] != s[:1]
        or not re.fullmatch("[ぁ-ゖ]{3}", s[:3])
        or not meaningful(text)
    ):
        return
    # Two- to four-mora stems. Different moras, independent of spelling.
    choices = set()
    for size in (2, 3, 4):
        tail = s[: size - 1]
        root = s[size - 1 : size * 2 - 1]
        if (
            len(root) != size
            or root[1:] != tail
            or len(s) < size * 2 + 1
            or len(set(root)) < 2
            or not re.fullmatch("[ぁ-ゖ]{2,4}", root)
            or root[0] in "ぁぃぅぇぉっゃゅょをん"
        ):
            continue
        choices.add(root[0])
    if len(choices) != 1:
        return
    first = next(iter(choices))
    prefix = first + s[:5]
    if fragile(first + s) != fragile(s) or not meaningful(first + text):
        return
    # Require an independent run of speech beginning near the first peak.
    hits = {"sense": [], "reazon": [], "haas": []}
    for r in readings:
        if r.engine not in hits or r.t0 > a + 0.20 or r.t0 < a - 0.78 or r.score < 0.63:
            continue
        if not r.k.startswith(prefix):
            continue
        section = letters(r)[:6]
        if len(section) != 6 or not all(p.anchored for p in section):
            continue
        onset, anchor = section[:2]
        if (
            onset.p < 0.49
            or anchor.p < 0.56
            or section[-1].t > b + 0.05
            or not 0.05 <= anchor.t - onset.t <= 0.28
            or any(y.t - x.t > 0.38 for x, y in zip(section, section[1:]))
        ):
            continue
        hits[r.engine].append((onset.t, onset.p, anchor.t, r.window))
    starts = []
    for t, p, u, w in hits["sense"]:
        if not a - 0.36 <= t <= a + 0.05 or abs(u - a) > 0.22:
            continue
        anchor = any(
            abs(x - t) <= 0.55 and abs(y - u) <= 0.50 and q + p >= 1.38 for x, q, y, _ in hits["reazon"]
        )
        fast = any(
            abs(x - t) <= 0.24 and abs(y - u) <= 0.24 and q >= 0.80 and q + p >= 1.48
            for x, q, y, _ in hits["haas"]
        )
        if not (anchor or fast):
            continue
        if len({v for z, _, _, v in hits["sense"] if abs(z - t) < 0.14}) < 2:
            continue
        starts.append(t)
    if not starts or max(starts) - min(starts) > 0.19:
        return
    t = median(starts)
    if not any(abs(run.start - t) < 0.18 and run.end > t + 0.35 for run in activity.runs(0.53, 0.12, 0.28)):
        return
    if activity.changes(t - 0.18, t + 0.52) or activity.stats(t - 0.03, t + 0.48)[1] > 0.14:
        return
    if voice(t - 0.05, t + 0.33) < 0.15 or not activity.stable_voice(t - 0.10, t + 0.40):
        return
    return [round(max(prior, min(a, t - 0.10)), 3), b, first + text]


def inflection_across_cut(left, right, readings, activity, voice):
    """A kana at a dangling auxiliary boundary may belong to the verb.

    Both recognizers must read the same continuous predicate, advancing
    through its ending on the same clock. Only accept a kanji actually
    heard at the cut, with a dictionary-compatible kana realization.
    """
    a, b, text = left
    c, d, tail = right
    raw = key(text)
    if not (
        0 <= c - b <= 0.13
        and 0.18 <= d - c <= 0.80
        and 0.65 <= b - a
        and d - a <= 6.4
        and 5 <= len(raw) <= 35
        and text.endswith(raw[-1:])
        and re.fullmatch("[あ-ゔ]", raw[-1])
        and re.fullmatch(r"(?:ます|ました|まして|ません|たい|たかった|ながら|れる|られる)[。.!！]?", tail)
    ):
        return
    suffix = key(tail)
    if activity.changes(b - 0.38, c + 0.32):
        return
    active, overlap, _, _ = activity.stats(b - 0.21, c + 0.24)
    if active < 0.67 or overlap > 0.12 or voice(b - 0.20, c + 0.22) < 0.13:
        return
    if not activity.stable_voice(b - 0.24, c + 0.24):
        return
    before = raw[-4:-1]
    votes = {}
    for r in readings:
        if r.engine not in ("sense", "reazon") or r.t0 > c + 0.16 or r.t1 < b - 0.10 or r.score < 0.70:
            continue
        if before + raw[-1] + suffix in r.k:
            return
        parts = letters(r)
        if not parts:
            continue
        m = re.search(re.escape(before) + "([一-龯])" + re.escape(suffix) + "$", r.k)
        if not m:
            continue
        k = m[1]
        if k in _GUARDED or not local_reading(k, raw[-1], suffix, False):
            continue
        pos = m.start(1)
        hit = parts[pos]
        rest = parts[pos + 1 :]
        if not (
            hit.anchored
            and hit.p >= 0.74
            and abs(hit.t - b) <= 0.20
            and all(p.anchored and p.p >= 0.55 for p in rest)
            and d - 0.34 <= rest[-1].t <= d + 0.26
            and all(0.025 <= q.t - p.t <= 0.31 for p, q in zip(parts[pos - 1 :], parts[pos:]))
        ):
            continue
        votes.setdefault(k, {}).setdefault(r.engine, []).append(hit.t)
    if len(votes) != 1:
        return
    k, proof = next(iter(votes.items()))
    if len(proof) != 2 or not any(abs(t - v) <= 0.20 for t in proof["sense"] for v in proof["reazon"]):
        return
    revised = text[:-1] + k + tail
    if fragile(text + tail) != fragile(revised) or is_outro(revised) or not meaningful(revised):
        return
    return [a, d, revised]


def restore_moras(rows, readings, activity, voice, lo, clean, allow):
    fixed = []
    edits = []
    for row in rows:
        revision = inflection_across_cut(fixed[-1], row, readings, activity, voice) if fixed else None
        if revision and clean(revision[2]) and allow(revision):
            edits.append(("word", fixed[-1][1], row[1]))
            fixed[-1] = revision
            continue
        prior = fixed[-1][1] if fixed else lo
        restored = recover_onset(row, prior, readings, activity, voice)
        if restored and clean(restored[2]) and allow(restored):
            edits.append(("onset", restored[0], row[1]))
            row = restored
        fixed.append(row)
    return fixed, edits


def impossible_rate(row, readings):
    """Conservative speech-length floor for implausible sub-second bursts.

    A kanji is counted as just one beat; small contracted kana count as
    zero. Never suppress a normal short reply or a corroborated utterance.
    """
    a, b, text = row
    if b - a >= 0.75:
        return False
    beats = len(re.sub("[^ぁ-ゖ一-龯ー]|[ぁぃぅぇぉゃゅょゎ]", "", key(text)))
    if beats < 6 or beats <= 18 * (b - a + 0.12):
        return False
    return not supported(text, a, b, readings)


def reconcile(
    rows, readings, lo, hi, activity, voice, clean, *, allow=lambda r: True, edges=(), witness=()
):
    """Choose from observed transcripts once, without feedback into ASR."""
    raw = sorted([list(r) for r in rows], key=lambda r: r[0])
    edits = []
    plausible = []
    for row in raw:
        if impossible_rate(row, readings):
            edits.append(("rate", row[0], row[1]))
        elif edges and misplaced(row, (e for e in edges if e[3] >= hi), readings, voice):
            edits.append(("boundary", row[0], row[1]))
        else:
            plausible.append(row)
    if edges:
        plausible, onsets = repair_orphans(plausible, edges, readings, activity, voice, hi, witness)
        edits.extend(onsets)
    plausible, repairs = restore_moras(plausible, [*readings, *witness], activity, voice, lo, clean, allow)
    edits.extend(repairs)
    kept = remove_echoes(plausible, readings)
    changes = activity.changes(lo, hi)
    out = []

    def emit(row):
        # Restored dialogue needs the same speaker check as the first
        # transcription. A detected change alone cannot justify a cut.
        parts = cut_dialogue(row, changes, readings)
        if len(parts) > 1:
            edits.append(("turn", row[0], row[1]))
        out.extend(parts)

    for row in kept:
        replacement = candidate_at(row, readings)
        if replacement:
            alternative, pair = replacement
            if (
                clean(alternative[2])
                and allow(alternative)
                and voice(alternative[0], alternative[1]) >= 0.096
            ):
                row = alternative
                edits.append(("reread", row[0], row[1]))
        else:
            revised = local_substitution(row, readings)
            if revised and clean(revised[2]) and allow(revised) and voice(*row[:2]) >= 0.15:
                row = revised
                edits.append(("word", row[0], row[1]))
        emit(row)
    for row in replacement_after_loop(plausible, kept, readings, lo, hi, activity):
        if (
            safe_interval(out, row[0], row[1], lo, hi)
            and clean(row[2])
            and allow(row)
            and voice(row[0], row[1]) >= 0.20
        ):
            emit(row)
            edits.append(("loop", row[0], row[1]))
    for row, pair in gap_proposals(out, readings, lo, hi, activity):
        a, b, text = row
        if not clean(text) or not allow(row):
            continue
        if voice(a, b) < 0.096:
            continue
        emit(row)
        edits.append(("fill", a, b))
    out.sort(key=lambda r: r[0])
    return out, edits


def replacement_after_loop(original, filtered, readings, lo, hi, activity):
    """Fallback for a primary decoder stuck in a loop.

    Two offsets of one decoder are one source. Use only an intact, stable
    phrase in place of a discarded loop, not to fill an arbitrary silence.
    Require independent local speech activity, several aligned peaks, and
    no objection concerning persons, numbers, negation, or a sign-off.
    """
    removed = [row for row in original if row not in filtered and not noise(row[2])]
    if len(removed) < 3:
        return
    groups = {}
    for reading in readings:
        if reading.engine != "reazon" or len(reading.k) < 4 or reading.score < 0.63:
            continue
        if fragile(reading.k) or not meaningful(reading.text) or is_outro(reading.text):
            continue
        if re.search(r"(?:[はをがにのっとで]|ですか|ましたか)$", reading.k):
            continue
        if sum(u.anchored for u in reading.units) < 3:
            continue
        groups.setdefault(reading.k, []).append(reading)
    for group in groups.values():
        for i, p in enumerate(group):
            for q in group[i + 1 :]:
                if abs(p.window - q.window) < 0.65:
                    continue
                # An extrapolated edge is not an acoustic peak. Rely on
                # the shared anchored letters below for fine timing.
                if max(abs(p.t0 - q.t0), abs(p.t1 - q.t1)) > 0.46:
                    continue
                if len(p.units) != len(q.units):
                    continue
                shared = [(a, b) for a, b in zip(p.units, q.units) if a.anchored and b.anchored]
                if len(shared) < 3 or max(abs(a.t - b.t) for a, b in shared) > 0.14:
                    continue
                agreement = sum((a.p + b.p) / 2 for a, b in shared) / len(shared)
                if agreement < 0.70 or min(max(a.p, b.p) for a, b in shared) < 0.62:
                    continue
                if any(
                    r.engine != p.engine
                    and r.t0 < p.t1
                    and r.t1 > p.t0
                    and r.score >= 0.65
                    and len(r.k) > 2
                    and ratio(p.k, r.k) < 0.50
                    for r in readings
                ):
                    continue
                if not any(a <= p.t0 and b >= p.t1 for a, b, _ in removed):
                    continue
                if any(a <= p.t1 + 0.65 and b >= p.t0 - 0.65 and p.k in key(t) for a, b, t in filtered):
                    continue
                span = safe_interval(filtered, min(p.t0, q.t0) - 0.22, max(p.t1, q.t1) + 0.25, lo, hi)
                if not span:
                    continue
                activity_p, overlap, _, _ = activity.stats(*span)
                if activity_p < 0.72 or overlap > 0.36:
                    continue
                yield [*span, p.text]
