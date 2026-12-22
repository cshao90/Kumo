"""Keep question/answer units intact when scheduling Sakura subtitle calls.

The caller supplies one continuous region at a time, stopping at uncertainty,
scene cuts and jump boundaries. Context is read-only source text. No added
turn can be saved as a caption or provide a previous Chinese translation.
"""

from __future__ import annotations

import re
import unicodedata


_END = re.compile(r"""[\s、，,。．…⋯.!?？！「」『』～〜]+$""")
_REACTION = re.compile(
    r"(?:あの|え(?:え|っ|っと)?|ああ?|はい|うん|うーん|なるほど|ほんと|本当|へえ|そう(?:ですか|ですね|か|だね)?|それで|まって|待って)"
)
_DIRECT = re.compile(
    r"^(?:(?:こ|そ|あ)(?:れ|んな|の人|いつ|っち|ちら|こ)|どう(?:やって|して|いう)|誰|どっち|どこ|何|なに)"
)
_CONNECT = re.compile(r"^(?:でも|けれど|つまり|それで|というか|じゃあ|だけど|だって|だから|あとね|いや、)")
_BOUND = re.compile(r"(?:から|けれども?|ので|けど|って|という|とは|には|でも|なら|[がをとでて])$")
_QUESTION = re.compile(
    r"(?:[?？][」』]*$|(?:んですか|でしたか|でしょうか|ませんか|なのかな|聞いたの|言ったの)[。！]?$)"
)


def bare(text):
    return _END.sub("", unicodedata.normalize("NFKC", text)).strip()


def question(text):
    return bool(_QUESTION.search(text.strip()))


def backchannel(text):
    return bool(_REACTION.fullmatch(bare(text)))


def cohesion(rows, i, events=()):
    """Penalty for cutting *before* row i. Never decide a speaker identity."""
    left, right = rows[i - 1], rows[i]
    end, start = left[1], right[0]
    gap = start - end
    a, b = left[2].strip(), right[2].strip()
    if gap > 4 or gap < -2 or not a or not b:
        return 0
    switch = any(kind == "change" and end - 0.18 <= x <= start + 0.18 for kind, x, _ in events)
    cost = 0.0
    if question(a):
        cost += 9.0 if not question(b) or backchannel(b) else 4.0
    if i >= 2 and backchannel(a) and question(rows[i - 2][2]) and end - rows[i - 2][1] < 2.6:
        cost += 7.0
    if (
        not switch
        and gap < 0.6
        and (
            a.endswith(("、", ",", "…"))
            or (_BOUND.search(bare(a)) and not a.endswith(("。", "！", "!", "？", "?")))
        )
    ):
        cost += 6.0
    if _DIRECT.match(b) or _CONNECT.match(b):
        cost += 3.0
    if backchannel(b):
        cost += 2.0
    if gap < 0.18:
        cost += 1.0
    return max(0.0, cost - 1.75 * max(0.0, gap - 0.45))


def batches(rows, events=(), limit=8):
    """Return exactly ceil(N/limit) contiguous calls, preserving every row."""
    if not 1 <= limit <= 8:
        raise ValueError("Expected 1 to 8 turns per request")
    n = len(rows)
    if n <= limit:
        return [(0, n)] if n else []
    count = (n + limit - 1) // limit
    weights = [0]
    for r in rows:
        weights.append(weights[-1] + len(r[2]))
    ideal = weights[-1] / count
    states = {0: (0.0, ())}
    for block in range(1, count + 1):
        available = {}
        first = max(block, n - (count - block) * limit)
        last = min(n - count + block, block * limit)
        for stop in range(first, last + 1):
            boundary = cohesion(rows, stop, events) if stop < n else 0.0
            for start, (prior, cuts) in states.items():
                length = stop - start
                if not 1 <= length <= limit:
                    continue
                size = weights[stop] - weights[start]
                # Balance long lines to avoid starving the final decoder
                # request, without making any extra calls or changing text.
                cost = (
                    prior
                    + boundary
                    + 0.7 * ((size - ideal) / max(10.0, ideal)) ** 2
                    + 0.09 * (length - n / count) ** 2
                )
                if length == 1 and limit >= 3:
                    cost += 2.0
                if stop not in available or cost < available[stop][0]:
                    available[stop] = (cost, cuts + ((start, stop),))
        states = available
    return list(states[n][1])


def halos(turns, prior, following):
    """Select minimal source context at an existing request boundary.

    An acknowledgement can separate a question from the real answer. Recover
    the intervening original turns in order, never a fabricated subject.
    """
    if not turns:
        return [], []
    left = [q.strip() for q in prior[-4:] if q.strip()]
    right = [q.strip() for q in following[:3] if q.strip()]
    start = turns[0]
    end = turns[-1]
    before = [left[-1][-80:]] if left and left[-1] != start else []
    after = [right[0][:80]] if right and right[0] != end else []
    if before:
        j = len(left) - 1
        while j > 0 and backchannel(left[j]) and not question(left[j]) and len(left) - j <= 2:
            j -= 1
        pending = j < len(left) - 1 and question(left[j])
        referent = _DIRECT.match(start) and len(bare(start)) <= 14
        if pending or (referent and j < len(left) - 1 and not backchannel(left[j])):
            if not question(start) or referent:
                before = [line[-60:] for line in left[j:]]
        elif (
            len(left) >= 2
            and referent
            and len(bare(left[-1])) <= 8
            and not question(left[-2])
            and not backchannel(left[-2])
        ):
            before = [line[-60:] for line in left[-2:]]
    if after and len(right) >= 2 and question(end) and backchannel(right[0]) and not question(right[0]):
        if not question(right[1]) and len(bare(right[0])) <= 5 and len(before) <= 1:
            after = [line[:60] for line in right[:2]]
    return before, after


def reaction(text):
    """A small closed class with no person, object, polarity reversal or action.

    Do not decide whether a standalone 'no' is discourse or a refusal.
    Preserve questions and repeated responses instead of flattening them.
    """
    s = unicodedata.normalize("NFKC", text).strip()
    if not re.fullmatch(r"[ぁ-ゖー]+[。.!?]?", s):
        return None
    return {"うん": "嗯", "はい": "嗯", "えっ": "啊", "へえ": "哦", "あっ": "啊", "うーん": "嗯…"}.get(
        bare(s)
    )


# Keep the distinction between a neutral vocalization, a positive reply,
# a question and a surprised reaction even when the proposed translation
# contains just two characters. Longer replies go to the normal translator.
_SOUND = re.compile(r"[嗯恩唔啊呀欸诶誒哦噢喔哎哈咦嗨呃哇]{1,3}")
_ACCEPT = re.compile(
    r"(?:嗯|啊|哦|好)?(?:好(?:的|啊|呀|吧|啦|嘞)?|行(?:啊|吧)?|可以|是(?:的|啊|呀|哇)?|[对對](?:啊|呀|的)?|[没沒][错錯]|(?:我)?(?:知道|明白|懂|了解|收到)(?:了|啦)?|[没沒][问問][题題])"
)
_SURPRISE = re.compile(
    r"(?:[诶誒咦啊哇哦])?(?:是[吗嗎]|是[这這][样樣](?:啊|呀)?|[这這][样樣]啊|原[来來]如此|原[来來]是[这這][样樣]|真的(?:[吗嗎啊呀])?|[什甚][么麼]|怎[么麼]了)"
)
_HELLO = re.compile(r"(?:喂|您好|你好|[请請][说說])")


def plausible_reaction(src, compact):
    if _SOUND.fullmatch(compact):
        return True
    form = bare(src)
    if (form in ("うん", "はい") and not question(src)) and _ACCEPT.fullmatch(compact):
        return True
    if form == "はい" and _HELLO.fullmatch(compact):
        return True
    if form in ("えっ", "あっ", "へえ") or question(src):
        return bool(_SURPRISE.fullmatch(compact))
    return False


def protect_reaction(src, line, *, spoken=False):
    """Discard an invented action on an isolated short response."""
    base = reaction(src)
    if not base or not line:
        return line
    if spoken and bare(src) == "あっ":
        ending = _vocal_ending(src)
        if ending is not None:
            return _vocal_line(ending, line, src)
    compact = re.sub(r"[\s、，,。.!！?？⋯…~～]", "", line)
    if not compact or plausible_reaction(src, compact):
        return line
    if question(src):
        return base.rstrip("…") + "？"
    return base + ("！" if src.endswith(("!", "！")) else "")


# Keep a Chinese sound on its own from becoming a new object or action.
# The same decision is used for the earlier natural-style check on あっ.
_VOCAL = re.compile(r"[あぁアァ][ぁァー~〜]{0,2}[っッ]?([。,.、!?…]{0,8})")
_EVENT_LABELS = (
    (r"COUGH(?:ING)?", r"(?:カフ|(?:[ゴゲコ]ホ){1,3})[ッー]?", "咳嗽声", "咳嗽聲"),
    (r"SNEEZ(?:E|ING)", r"(?:ハッ?)?クシ[ュョ]ー?ン[ッー]?", "喷嚏声", "噴嚏聲"),
    (r"APPLAUSE|CLAPPING", r"パチ(?:パチ){1,3}", "掌声", "掌聲"),
    (r"LAUGHTER|LAUGHING", r"(?:ハハ|フフ|ヘヘ)[ハフヘッー]{0,3}", "笑声", "笑聲"),
)
_VOICE_MARKS = re.compile(r"""[\s、，,。.!！?？⋯…~～—–ー「」『』“”‘’"'（）()]""")
_SHORT_SOUND = re.compile(r"(?:[唉哟喲哎哇咦啊哦啦哼呀]{1,3}|哎[哟喲唷呦]|啊哈|呀哈|哇塞|嗯哼|噫|咿|嗷)")


def _vocal_ending(src):
    # Folding compatibility characters can turn an enclosed option into
    # a syllable. Only consider a genuine kana at the start of the ASR cue.
    s = src.strip()
    if not s or s[0] not in "あぁアァｱｧ":
        return None
    s = unicodedata.normalize("NFKC", s)
    match = _VOCAL.fullmatch(re.sub(r"[.⋯]{2,}|⋯", "…", s))
    return None if not match else match.group(1)


def _vocal_line(ending, line, src):
    compact = _VOICE_MARKS.sub("", line)
    if (not compact or _SOUND.fullmatch(compact) or _SHORT_SOUND.fullmatch(compact)
            or re.fullmatch(r"[aAＡａあアⒶⓐ]", compact) or _SURPRISE.fullmatch(compact)):
        return line
    if "?" in ending:
        if re.search("[？?]", line) and _ACCEPT.fullmatch(compact):
            return line
        return "啊？"
    # A clipped exclamation does not mean the speaker has agreed to do
    # something. Do not reuse the full yes/okay vocabulary for it.
    if re.fullmatch(r"(?:[啊哦][对對]了|[是对對][啊呀])", compact):
        return line
    if (not re.search(r"[っッｯ]", src) and _ACCEPT.fullmatch(compact)
            and not re.search(r"(?:[没沒][问問][题題]|收到)", compact)):
        return line
    if "!" in ending:
        return "啊！"
    return "啊…" if "…" in ending else "啊"


def spoken_annotation(src, line, traditional):
    """Render only a closed set of sound-only Japanese ASR cues."""
    if not line or not line.strip() or len(src) > 48:
        return line
    ending = _vocal_ending(src)
    if ending is not None:
        return _vocal_line(ending, line, src)
    # A paired marker or a capitalized label plus its phonetic echo must
    # occupy the whole line. Neither unmarked token alone is evidence.
    s = unicodedata.normalize("NFKC", src).strip()
    if not s or (not s[0].isascii() and s[0] != "【"):
        return line
    for label, echo, zh, hant in _EVENT_LABELS:
        tag = rf"(?:{label})"
        marked = rf"(?:\[{tag}\]|\({tag}\)|【{tag}】)"
        if re.fullmatch(rf"(?:{marked}(?:[ \t]*{echo})?|{tag}[ \t]+{echo})[。.!]?", s):
            return "（" + (hant if traditional else zh) + "）"
    return line
