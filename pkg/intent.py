"""Narrow second readings for missing information in spoken translations.

A question which asks for a place cannot be answered by yes or no. A single
manner adverb can modify a nearby action, but it is not another occurrence
of that action. Request a new model reading for missing information. An
unsupported first-person subject may be omitted on corroborated exchanges.
No new speaker identities or timestamps are assigned.
"""

from __future__ import annotations

import re
import unicodedata


def _terms(entries):
    return [(re.compile(src), re.compile(out)) for src, out in entries]


# Restrict checks to direct, unquoted, single-clause questions. Alternative
# Chinese expressions count as evidence to keep the existing reading.
_QUESTIONS = _terms(
    [
        (r"どこ|何処", r"哪|何[处處地方]|什[么麼](?:地方|位置)|[啥甚]地方"),
        (r"誰|だれ|どなた", r"[谁誰]|哪(?:一|几|幾|两|兩)?[位个個些家边邊方]|什么人|什麼人|何人|哪一名"),
        (
            r"(?<![こあそどな])いつ(?!つ|の間|つも)",
            r"何[时時]|什[么麼][时時]候|什[么麼][时時][间間]|哪|[几幾]点|[几幾]點|[几幾][时時号號月年日]|多[久长長会會]|啥[时時]|[什啥](?:么|麼)?[时時]",
        ),
        (
            r"(?:何[時分点]|なんじ)(?!代|間|も|か|ゃ|ゅ|ょ|な)",
            r"何[时時]|[几幾]|什[么麼][时時]|多少|多久|多[长長]|哪天|[时時]刻",
        ),
        (
            r"何[回本枚個台人杯年歳才]目?(?!か|も|でも)|いくつ|いくら",
            r"多少|[几幾]|多[大久长長少贵貴]|[价價][格钱錢]|哪一",
        ),
        (
            r"どうして(?=[^るい]|$)|なぜ|何故",
            r"怎|[为為]什|[为為]何|原因|理由|咋|干[吗嘛啥]|幹[嘛啥]|[为為]啥|何必",
        ),
        (r"どっち|どれ(?!くらい|ぐらい|ほど)", r"哪|什[么麼]|[谁誰]|怎|如何|[孰何]|多[长長大远遠]|多久"),
    ]
)
_SKIP = re.compile(
    r"[『』「」“”\"<>]|[。?!！].|なら|たら|(?:て|と)言|かどうか|って聞|それとも|"
    r"どうして(?:も|る|い)|どこ(?:にも|でも|とも|も|か(?!ら)|まで[も])|"
    r"いつ(?:も|か(?!ら)|でも|だって)|(?:誰|だれ|どなた|どっち|どれ|何処)(?:か(?!ら)|も|でも|にも)|"
    r"いくら(?:でも|か|も)|いくつ(?:でも|か|も)|何(?:回|本|枚|個|分|人|杯|時)(?:も|か|でも)|"
    r"どうして[い良]|何故か|なぜか|(?<!何)何時(?:代|間)"
)

_MODIFIERS = _terms(
    [
        (
            r"ちゃんと|しっかり|きちんと|きっちり",
            r"好好|[认認]真|仔[细細]|妥[当當善]|[稳穩]|[确確][实實]|正[经經常]|[规規矩]|老[实實]|用心|清楚|[认認]清|[牢紧緊]|乖|[严嚴]格|精神|振作",
        ),
        (r"ゆっくり|ゆっくりと", r"慢|[缓緩]|[从從]容|不急|[放休]松|好好|悠[闲閒]"),
        (r"そっと|やさしく|優しく", r"[轻輕]|[温溫][柔和]|悄|小心|安[静靜]|[别別][动動]|慢"),
        (r"もう少し|もうすこし|もうちょっと", r"一[点點会會些下]|再|[还還]|[马馬]上|差[点點]|快了"),
        (r"もっと|もっともっと", r"更|再|多|[还還]|[点點]|[继续繼續]"),
        (r"もう一回|もう一度", r"再|重|又|一[遍次回]"),
        (r"はやく|早く|速く|急いで", r"快|[赶趕]|[急抓]|[早速]|[赶趕]紧"),
    ]
)
_PARTICLE = re.compile(r"[的得地着著了过過吗嗎呢和而就才也或并並被把让讓与與]")


def plain(text):
    return re.sub(r"[\s、，,。．.…⋯!?！？～~「」『』]+", "", unicodedata.normalize("NFKC", text))


def expectation(src):
    text = unicodedata.normalize("NFKC", src).strip()
    if len(text) > 50:
        return None
    if text.endswith("?"):
        core = text[:-1].strip()
        if _SKIP.search(core):
            return None
        keys = [trans for original, trans in _QUESTIONS if original.search(core)]
        if len(keys) == 1:
            return "question", keys[0]
    elif not re.search(r"[「」『』?]", text):
        for source, trans in _MODIFIERS:
            if source.fullmatch(plain(text)):
                return "modifier", trans
    return None


# An internal negative relative clause is not tested by a sentence-final
# polarity check. Require the same *positive* predicate in the old draft.
_NEG = re.compile("[不没沒未无無非别別甭禁拒难難莫免勿]|[从從]未|切忌|毫[无無]|避[开開免]")
_PREDICATES = _terms(
    [
        (r"(?:使わ|使え|使って[い]?|つかわ)ない", r"使用|(?<!作)用(?![户戶])"),
        (r"(?:知ら|知って[い]?|しら)ない", r"知道|[认認][识識]|熟悉|了解"),
        (r"(?:食べ(?:られ|てい|て)?|たべ)ない", r"吃|用餐"),
        (r"(?:飲[まめ]|飲んで[い]?)ない", r"喝|[饮飲]"),
        (r"(?:見(?:られ|てい|て)?|観(?:てい|て)?|みてい)ない", r"看|[见見]"),
        (r"(?:書[かけ]|書いて[い]?)ない", r"[写寫]"),
        (r"(?:読[まめ]|読んで[い]?)ない", r"[读讀阅閱]|看"),
        (r"(?:行[かけ]|行って[い]?|いけ)ない", r"去|出[发發]"),
        (r"(?:会[わえ]|会って[い]?)ない", r"[见見]|[碰遇]到"),
        (r"(?:届[かき]|届いて[い]?)ない", r"到|收"),
    ]
)
_NEG_SKIP = re.compile(
    r"[?？「」『』“”]|[。！!].|(?:なく|なけれ|なら|たら|かもしれ|なくちゃ|じゃな|ではな|"
    r"とは限|わけ|べき|ちゃいけ|てはいけ|しか|ていけない|てはならない|はず|て済)"
)
_AFTER = re.compile(
    r"(?:[がもはにとをのだでねよぞない。、…!?？!かけずし](?:$|(?=けど))|と|で|かも|かと|から|ので|のに|なら|まま|うち|こと|もの[でだ]|の[はがも]|そう|でしょう|らしい|です|って|じゃ|よう|とは|わけ|けれ|けど|だろ|んだ)"
)


def missing_negative(src, compact):
    if (
        src.count("ない") != 1
        or len(src) > 50
        or _NEG_SKIP.search(src)
        or _NEG.search(compact)
        or re.search(r"[只唯][有好能]|[差险險]点|差點|要是|[假如]果|[谁誰哪]知|陌生|[已曾]否", compact)
    ):
        return
    for predicate, zh in _PREDICATES:
        hit = predicate.search(src)
        if not hit:
            continue
        rest = plain(src[hit.end() :])
        # Only an explicit relative clause with a following noun, not a
        # standalone predicate, invitation or conditional expression.
        if rest and not _AFTER.match(rest) and zh.search(compact):
            return zh


def deficit(src, current, neighbours):
    """A diagnostic only, not a veto. No repair without an independent reading."""
    s, t = plain(src), plain(current)
    if not s or not t or "〔原文〕" in current:
        return None
    verb = missing_negative(src, t)
    if verb:
        return "negative", verb
    required = expectation(src)
    if required:
        kind, rule = required
        if rule.search(t):
            return None
        if kind == "question":
            return required
        # Do not replace a natural, elliptical clause just because it used
        # an unfamiliar synonym. Look for a phrase copied from its neighbour.
        if len(t) >= 2:
            for other_src, other_line in neighbours:
                z = plain(other_line)
                if s == plain(other_src) or len(z) < 2 or "〔原文〕" in z:
                    continue
                if any(t[i : i + 2] in z for i in range(len(t) - 1)):
                    return required
    if len(s) >= 3 and _PARTICLE.fullmatch(t) and not re.fullmatch(r"[あいうえおーっんぁぃぅぇぉ]+", s):
        return "particle", None
    return None


def recovered(problem, src, old, new):
    """Require the particular distinction that was missing, with no new story."""
    kind, rule = problem
    t = plain(new)
    if not t or t == plain(old) or "〔原文〕" in new or _PARTICLE.fullmatch(t):
        return False
    if len(t) > max(10, int(len(plain(src)) * 1.8) + 2):
        return False
    if re.search(r"[ぁ-ゖァ-ヺ]|[\r\n]|[。！？!?].+", new):
        return False
    if kind == "modifier":
        if len(t) > 7 or re.search(r"[我你您他她它们們男女不别別没沒还還吗嗎]|[?？]", new):
            return False
        return bool(rule.search(t))
    if kind == "negative":
        if (
            "?" in new
            or "？" in new
            or len(_NEG.findall(t)) > 2
            or re.search(r"不得不|不能不|不能没|并非不|不可能不|不是不|未必|[说說]不定|[难難][说說]", t)
        ):
            return False
        action = rule.search(t)
        if not action or not _NEG.search(t[max(0, action.start() - 5) : action.start()]):
            return False
    if kind == "question":
        if not rule.search(t) or re.search(r"回答|翻[译譯]|[这這]句", t):
            return False
        if not re.search(r"[誰谁哪何怎咋几幾]|多少|多久|多大|什[么麼]|[?？]", new):
            return False
    new_people = set(re.findall("[我你您他她它]", new))
    old_people = set(re.findall("[我你您他她它]", old))
    if old_people and new_people and old_people != new_people:
        return False
    if new_people - old_people:
        # An isolated retry loses the context for an omitted subject.
        for person in new_people - old_people:
            if not re.search(
                {
                    "我": "私|俺|僕|あたし",
                    "你": "君|あなた|お前",
                    "您": "あなた|貴方",
                    "他": "彼(?!女)",
                    "她": "彼女",
                    "它": "それ|これ",
                }[person],
                src,
            ):
                return False
    return not bool(re.search(r"[他她它]们|[他她它]們", new) and not re.search(r"ら|たち|達", src))


def reading_ok(src, old, alternate, problem, neighbours, target):
    from contextual import (
        RAW,
        ZH_NEG,
        _Dialogue,
        _ACTIONS,
        bad_line,
        check_meaning,
        unsupported_outro,
    )

    if not isinstance(alternate, str) or not alternate.strip() or RAW in alternate:
        return False
    if (
        bad_line(target, src, alternate)
        or unsupported_outro(target, "ja", src, alternate)
        or check_meaning(src, alternate)
        or not recovered(problem, src, old, alternate)
    ):
        return False
    if any(plain(t) == plain(alternate) and plain(src) != plain(s) for s, t in neighbours if t):
        return False
    if _Dialogue([(0.0, 1.0, src, old)], 0).issues(alternate):
        return False
    if problem[0] != "negative" and bool(ZH_NEG.search(old)) != bool(ZH_NEG.search(alternate)):
        return False
    if problem[0] == "question" and missing_negative(src, plain(alternate)):
        return False
    for ja, zh in _ACTIONS:
        if ja.search(src):
            action = zh.search(old)
            if action and not zh.search(alternate):
                # A shortened verb can stand alone in Chinese, e.g. 等着 → 等.
                if action[0][0] not in "等喝吃读讀写寫回看" or action[0][0] not in alternate:
                    return False
        elif zh.search(alternate) and not zh.search(old):
            return False

    # An isolated retry must not acquire numbers, new Latin terms, or
    # an unsolicited gendered name from another turn.
    def codes(t):
        return re.findall(r"[A-Za-z]+|[0-9]+", unicodedata.normalize("NFKC", t))

    if codes(alternate) != codes(old) or codes(old) != codes(src):
        return False
    quantities = re.compile(
        r"[二两兩三四五六七八九十百千万萬亿億零]+|一(?=[本台条條箱只隻辆輛万元萬天日小时小時桶件])"
    )
    if quantities.findall(alternate) != quantities.findall(old):
        return False
    return not re.search(r"您们|妳|先生|小姐|女士|太太", alternate)


def same_question(src, other):
    """Only an exact, non-trivial question within the current trusted dialogue."""

    def form(t):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", t))

    value = form(src)
    return len(plain(value)) >= 4 and value.endswith("?") and value == form(other)


def shared_reading(old, candidates):
    """The repeated line can restore a role-neutral missing question word.

    Do not transfer a different subject, figure, possessive, or new locations
    inferred by the translator. Only an insertion of a question word into the
    existing wording is eligible. Multiple conflicting repairs veto reuse.
    """
    from collections import defaultdict

    def base(t):
        return re.sub(r"[吗嗎呢啊呀吧啦]+$", "", plain(t))

    signature = base(old)
    if len(signature) < 2:
        return
    choices = defaultdict(list)
    for proposed in candidates:
        fixed = base(proposed)
        if len(fixed) <= len(signature) or len(fixed) - len(signature) > 7:
            continue
        # An entire existing predicate must survive, in the same order.
        new_size = len(fixed) - len(signature)
        for offset in range(len(signature) + 1):
            extra = fixed[offset : offset + new_size]
            if fixed[:offset] + fixed[offset + new_size :] == signature and re.fullmatch(
                r"(?:[在去到从從向往])?(?:哪(?:[里裡裏儿兒边邊处處位个個方天些]|个地方|個地方)?|[谁誰]|[为為]什[么麼]|何[时時地处處]|什[么麼][时時]候|多[大少久远遠]|[几幾](?:[点點时時次天个個杯本位])?)",
                extra,
            ):
                choices[fixed].append(proposed)
                break
    if len(choices) == 1:
        return next(iter(choices.values()))[0]


# An omitted subject need not turn into the same "I" on both sides of
# a question and an answer. Look for an echo of the predicate in the
# listener's own reply. Never assign identities or alternate on row numbers.
_PAIR_LEAD = re.compile(
    r"^(?:ねえ?|なあ|おい|あの|じゃあ?|でも|あれ|えっ?|ちょっと(?:待って|まって)?|待って|まって)"
)
_QUESTION_END = re.compile(r"(?:のですか|んですか|んか|のか|かい|ですか|か|の)$")
_PERCEPTION = re.compile(
    r"(?:[分解判]かる|わかる|知って[い]?る|覚えて[い]?る|おぼえて[い]?る|見える|聞こえる|聞いて[い]?る)"
)
_ABILITY = re.compile(r"(?:できる|[一-鿿][えけげせぜてでねべめれ]る|[一-鿿](?:べ|き|み|け)?られる)")
_FIRST_Q = re.compile(
    r"^((?:等一下|等一等|等会儿?|等會兒?|等等|且慢|慢着|慢著|喂|啊|咦|那么|那麼|那|可是|不过|不過)"
    r"[，,、。！!… ]{0,2})?我([一-鿿]{2,10}?)(吗|嗎|呢|么|麼|嘛)?([?？])$"
)
_YES = r"(?:もちろん|勿論|ああ|うん|ええ|はい|ちゃんと|そう(?:だ|です)?(?:よ|ね)?)?"
_ENDING = r"(?:んだ|わ|の|だ|んです)?(?:よ|ね|さ|ぞ|よね|よな)?"


def _question_predicate(src):
    from contextual import _JA_PERSON

    s = unicodedata.normalize("NFKC", src).strip()
    if (
        not s.endswith("?")
        or _JA_PERSON.search(s)
        or len(s) > 25
        or re.search(r"[「」『』“”\"。!]|自分|[?].|かな[?]$", s)
    ):
        return ""
    value = _QUESTION_END.sub("", _PAIR_LEAD.sub("", plain(s)))
    return value if _PERCEPTION.fullmatch(value) or _ABILITY.fullmatch(value) else ""


def _near(left, right):
    return (
        len(right) >= 4 and bool(right[3]) and "〔原文〕" not in right[3] and -0.05 <= right[0] - left[1] <= 3
    )


def _affirmation(text):
    # A reply claiming that someone ELSE can do it, a contradictory
    # negative, or a second question cannot identify the original addressee.
    return not re.search(
        r"[你您妳他她它谁誰咱们們没沒不无無免怎哪否未别別]|[?？「」『』]", text
    ) and not plain(text).endswith(("吗", "嗎", "呢", "么", "麼", "嘛"))


def _hearer(stem, other, following, clause):
    from contextual import _JA_FIRST

    spoken = plain(other[2])
    reply = plain(other[3])
    if not (clause in reply or (len(clause) >= 3 and clause[0] in "能会會" and clause[1:] in reply)):
        return False
    if other[2].strip().endswith(("?", "？")):
        # Quoted question followed by a personal answer. All three Japanese
        # turns must echo the predicate. "Did you ask me...?" on its own
        # cannot establish the role.
        if not following or not _near(other, following[0]):
            return False
        quoted = r"(?:" + _JA_FIRST + r"が)?" + stem + r"(?:かい?|のか|の|んですか)?(?:って|ですって|だって)"
        third = following[0]
        echo = re.match(r"^(?:你|您)?(?:是|在|是在)?[问問]我(?![们們的])", reply)
        # Avoid interpreting an object such as "my sister" after "ask me".
        tails = (clause, clause[0] + "不" + clause, "能不能" + clause, "会不会" + clause, "會不會" + clause)
        return (
            re.fullmatch(quoted, spoken)
            and echo
            and reply[echo.end() :].startswith(tails)
            and not re.search(r"[你您妳他她它谁誰咱们們我]", reply[echo.end() :])
            and not re.search(r"[?？「」『』]", third[2])
            and _affirmation(third[3])
            and re.fullmatch(_YES + stem + _ENDING, plain(third[2]))
        )
    if re.search(r"[?？「」『』]", other[2]) or not _affirmation(other[3]):
        return False
    if re.fullmatch(_YES + _JA_FIRST + r"(?:は|が)?" + stem + _ENDING, spoken):
        return re.match(r"^(?:是的|对|對|嗯|是啊|当然|當然)?我(?![们們的])", reply)
    # Perception questions such as whether someone can hear. A repetition
    # with an unrelated noun, a request or a new question is not an answer.
    return _PERCEPTION.fullmatch(stem) and re.fullmatch(_YES + stem + _ENDING, spoken)


def reply_owner(observations, i, target):
    """Use only an elliptical wording when the respondent owns this action."""
    from contextual import bad_line, check_meaning, _Dialogue

    row = observations[i]
    if i + 1 >= len(observations) or "我" not in row[3]:
        return
    subject = _FIRST_Q.fullmatch(row[3].strip())
    if not subject:
        return
    prefix, clause, particle, punct = subject.groups()
    if re.search(
        r"[我你妳您他她它咱谁誰哪么麼何让讓先替给給自己]|或者|是否|得不|不能|可以|还会|還會|想要", clause
    ) or clause.startswith(("们", "們", "的", "也", "还", "還", "连", "連", "才", "就", "却", "卻")):
        return
    stem = _question_predicate(row[2])
    other = observations[i + 1]
    if not stem or not _near(row, other):
        return
    if i > 0 and _near(observations[i - 1], row):
        prev = observations[i - 1][2]
        if re.search(
            r"(?:私|俺|僕|自分|わたし|おれ|ぼく|あたし|君|あなた|彼女?)(?:のこと|なら|は|に|が|でも|だって)?[、。…]?$",
            prev,
        ):
            return
    if not _hearer(stem, other, observations[i + 2 : i + 3], clause):
        return
    lead = prefix or ""
    if lead and re.fullmatch(r"[一-鿿]+", lead):
        lead += "，"
    candidate = lead + clause + (particle or "") + punct
    if (
        bad_line(target, row[2], candidate)
        or check_meaning(row[2], candidate)
        or _Dialogue([row, other], 0).issues(candidate)
    ):
        return
    return candidate


def reread(rows, values, previous, following, engine, target, interrupt, budget):
    """Act on a finished review block, never use drafts from another interval.

    At most two independent requests across a complete review batch. A short
    answer and its translations remain separate. A cancelled batch cannot
    leak a partially rechecked answer into the timeline.
    """
    from contextual import Jumped, RAW
    from http.client import HTTPException

    if target not in ("zh", "zh-Hant") or not isinstance(values, list) or len(rows) != len(values):
        return values
    if not all(isinstance(v, str) and v.strip() and RAW not in v for v in values):
        return values
    observations = [*previous[-3:], *[(*r[:3], v) for r, v in zip(rows, values)], *following[:3]]
    result = values[:]
    plans = []
    priority = {"negative": 0, "question": 1, "modifier": 2, "particle": 3}
    for i, ((a, b, src, draft), text) in enumerate(zip(rows, values)):
        origin = min(len(previous), 3) + i
        context = []
        repetitions = []
        for sign in (-1, 1):
            current = observations[origin]
            for k in range(1, 9):
                j = origin + sign * k
                if not 0 <= j < len(observations):
                    break
                other = observations[j]
                gap = other[0] - current[1] if sign == 1 else current[0] - other[1]
                if gap < -0.15 or gap > 4.0:
                    break
                if len(other) >= 4 and other[3]:
                    if k <= 3:
                        context.append((other[2], other[3]))
                    if abs(other[0] - a) <= 9 and RAW not in other[3] and same_question(src, other[2]):
                        repetitions.append(other[3])
                current = other
        needed = deficit(src, text, context)
        if needed:
            plans.append((priority[needed[0]], i, needed, context, repetitions))
        elif "我" in text:
            revised = reply_owner(observations, origin, target)
            if revised:
                result[i] = revised
    if not plans:
        return result
    for _, i, problem, context, repetitions in sorted(plans, key=lambda p: (p[0], p[1])):
        if interrupt():
            raise Jumped()
        src, old, draft = rows[i][2], values[i], rows[i][3]
        # Prefer recovering a valid draft over asking for a third reading.
        if old != draft and reading_ok(src, old, draft, problem, context, target):
            result[i] = draft
            continue
        if problem[0] == "question" and repetitions:
            match = shared_reading(old, repetitions)
            if match and reading_ok(src, old, match, problem, context, target):
                result[i] = match
                continue
        if budget[0] < 1:
            continue
        budget[0] -= 1
        data = {"原句": {"1": src}, "前一句": "", "后一句": "", "风格": "natural"}
        try:
            reply = engine.ask("", data, ["1"])
            if interrupt():
                raise Jumped()
            if not isinstance(reply, dict) or set(reply) != {"1"} or not isinstance(reply["1"], str):
                continue
            text = reply["1"].strip()
            converter = engine.traditional if target == "zh-Hant" else engine.converter
            alternate = converter.convert(text)
            if reading_ok(src, old, alternate, problem, context, target):
                result[i] = alternate
        except (OSError, HTTPException, RuntimeError, ValueError, KeyError, TypeError, IndexError):
            # Optional second readings cannot erase a completed normal review.
            continue
    return result
