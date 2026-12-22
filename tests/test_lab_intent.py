"""Independent intent checks. Tests concern constraints, not model quality."""

from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import contextual
import intent


class SpeakerEcho(TestCase):
    def read(self, chain, target="zh"):
        rows = [[i * 1.5, i * 1.5 + 1.1, s, t] for i, (s, t) in enumerate(chain)]
        engine = Mock()
        original = [t for _, t in chain]
        text = intent.reread(rows, original, [], [], engine, target, lambda: False, [2])
        engine.ask.assert_not_called()
        self.assertEqual(text[1:], original[1:])
        return text[0]

    def test_echo_supported_by_reply(self):
        chain = [
            ("ちょっと待って聞こえるのか？", "等一下我听得见吗？"),
            ("聞こえるのかって？", "你问我听不听得见？"),
            ("ええ、聞こえるわよ！", "当然听得见！"),
        ]
        self.assertEqual(self.read(chain), "等一下，听得见吗？")
        self.assertEqual(self.read(chain[:2]), chain[0][1])
        self.assertEqual(self.read(chain[:2] + [("見えるよ", "看见了")]), chain[0][1])
        self.assertEqual(self.read([chain[0], ("聞こえるのかって？", "听得见吗？"), chain[2]]), chain[0][1])
        self.assertEqual(
            self.read([chain[0], ("聞こえるのかって？", "你问我看不看得见？"), chain[2]]), chain[0][1]
        )

    def test_ambiguous_chinese_reply_cannot_set_the_role(self):
        q = ("聞こえるか？", "我听得见吗？")
        echo = ("聞こえるかって？", "你问我听不听得见？")
        answer = ("聞こえるよ", "听得见。")
        for turns in [
            [q, (echo[0], "你问我他听得见吗？"), answer],
            [q, (echo[0], "你问我妹妹听得见吗？"), answer],
            [q, echo, (answer[0], "我没听见。")],
            [q, echo, (answer[0], "不，听得见吗？")],
            [q, echo, (answer[0], "他听得见。")],
            [q, ("私は聞こえる", "我听得见吗")],
            [q, ("私は聞こえる", "我没说我听得见")],
            [q, ("聞こえるよ", "你听得见")],
            [q, ("聞こえるよ", "听得见么")],
        ]:
            self.assertEqual(self.read(turns), q[1], turns)

    def test_explicit_first_person_response(self):
        for q, a, pronoun, predicate in [
            ("分かる？", "僕は分かるよ。", "我", "明白"),
            ("見えるの？", "うん、私は見えるわ。", "我", "看得见"),
            ("泳げるか？", "俺は泳げる。", "我", "会游泳"),
            ("行けるの？", "私は行けるよ。", "我", "能去"),
            ("聞こえる？", "私は聞こえる。", "我", "聽得到"),
        ]:
            line = pronoun + predicate + "吗？"
            self.assertEqual(self.read([(q, line), (a, "我" + predicate + "。")]), predicate + "吗？", q)

    def test_ambiguous_questions_keep_roles(self):
        for q, answer in [
            ("私が行けるの？", "俺は行けるよ"),
            ("お前が行けるの？", "俺は行けるよ"),
            ("行ってもいい？", "うん、いいよ"),
            ("行けるかな？", "俺は行けるよ"),
            ("行けるの？", "うん"),
            ("行けるの？", "彼は行けるよ"),
            ("行けるの？", "僕は行けないよ"),
            ("行けるの？", "俺が行けるかって？"),
            ("「行けるの？」って聞いたの？", "俺は行けるよ"),
            ("行けるの？", "僕は行けるの？"),
            ("行けるの？", "俺は行けるけど"),
        ]:
            self.assertEqual(self.read([(q, "我能去吗？"), (answer, "我能去。")]), "我能去吗？")
        for old in ["我们能去吗？", "你让我去吗？", "他能去吗？", "那我也能去吗？", "只有我能去吗？"]:
            self.assertEqual(self.read([("行けるの？", old), ("俺は行けるよ", "我能去。")]), old)

    def test_perception_turn_needs_a_matching_answer(self):
        for q, a, qdraft, reply, expected in [
            ("聞こえるか？", "うん、聞こえるよ", "我听得见吗？", "嗯，我听得见", "听得见吗？"),
            ("分かる？", "ああ、分かるよ", "我明白吗？", "嗯，明白", "明白吗？"),
            ("知ってる？", "もちろん知ってる", "我知道嗎？", "當然知道", "知道嗎？"),
            ("見えるか？", "見えるの？", "我看得见吗？", "看得见吗？", "我看得见吗？"),
            ("見えるか？", "何が見えるの？", "我看得见吗？", "能看得见什么？", "我看得见吗？"),
            ("話せる？", "話せるよ", "我会说吗？", "会说啊", "我会说吗？"),
            ("分かる？", "分かる", "我明白吗？", "他明白", "我明白吗？"),
            ("見える？", "見える", "我看得见吗？", "看不见", "我看得见吗？"),
            ("聞こえるか？", "聞こえるね", "我听得见吗？", "他听得见", "我听得见吗？"),
            ("分かる？", "全員分かるよ", "我明白吗？", "大家都明白。", "我明白吗？"),
        ]:
            self.assertEqual(self.read([(q, qdraft), (a, reply)]), expected, (q, a, reply))

    def test_never_bridge_silence_or_overlap(self):
        a = [0.0, 1.0, "走れる？", "我能跑吗？"]
        b = [1.2, 2.1, "私は走れるよ", "我能跑。"]
        self.assertEqual(intent.reply_owner([a, b], 0, "zh"), "能跑吗？")
        for t in [0.1, 4.1]:
            self.assertIsNone(intent.reply_owner([a, [t, t + 1, *b[2:]]], 0, "zh"))
        self.assertIsNone(
            intent.reply_owner([[0.0, 1.0, "私は", "我"], [1.0, 2.0, *a[2:]], [2.3, 3.0, *b[2:]]], 1, "zh")
        )


class QuestionPreservation(TestCase):
    def test_lost_slot_cannot_be_replaced_with_yes_or_no(self):
        for jp, old, better in [
            ("どこで待てばいい？", "等着就好吗？", "要在哪儿等？"),
            ("どこから来たの？", "来了吗？", "从哪里来的？"),
            ("何処で買うの？", "要买吗？", "在哪里买？"),
            ("いつから始まる？", "要开始了吗？", "什么时候开始？"),
            ("誰が電話した？", "打电话了吗？", "谁打的电话？"),
            ("何時に帰るの？", "要回家吗？", "几点回家？"),
            ("みかんはいくつ？", "有橘子吗？", "有几个橘子？"),
            ("どうして帰るの？", "要回去吗？", "为什么要回去？"),
            ("どっちが好き？", "喜欢吗？", "喜欢哪一个？"),
        ]:
            with self.subTest(jp=jp):
                issue = intent.deficit(jp, old, [])
                self.assertIsNotNone(issue)
                self.assertEqual(issue[0], "question")
                self.assertIsNone(intent.deficit(jp, better, []))
                self.assertTrue(intent.reading_ok(jp, old, better, issue, [], "zh"))
                self.assertFalse(intent.reading_ok(jp, old, "可以吗？", issue, [], "zh"))

    def test_do_not_misread_indefinites_or_embedded_speech(self):
        for src in (
            "いつも来るの？",
            "いつか行ける？",
            "どこか行く？",
            "誰でもいい？",
            "誰かいる？",
            "何時間も待った？",
            "いくつか買う？",
            "何度も読む？",
            "どうしても必要？",
            "今どうしてる？",
            "「誰？」って聞いたの？",
            "何人か来ますか？",
            "どれも好き？",
            "誰がいつ帰る？",
            "そいつ、大丈夫？",
            "あいつは学生？",
            "いつの間に？",
            "どこでもいい？",
            "何時代の人？",
            "どこに行くかは分からない",
            "どこで会うかどうか決めた？",
        ):
            with self.subTest(src=src):
                self.assertIsNone(intent.deficit(src, "没问题吗？", []))

    def test_reject_new_people_numbers_negation_and_neighbour_echo(self):
        src, old = "どこで読む？", "要读吗？"
        problem = intent.deficit(src, old, [])
        for alt in (
            "她在哪儿读？",
            "要在哪儿读三本书？",
            "能在哪里读2本？",
            "在哪儿吃？",
            "在哪儿不读？",
            "上哪儿读？\n明天。",
            "这是在问哪里？",
            "在哪儿读？",
            "〔原文〕どこ？",
        ):
            with self.subTest(alt=alt):
                self.assertFalse(
                    intent.reading_ok(src, old, alt, problem, [("どこで読むの", "在哪儿读？")], "zh")
                )


class RecoveredReading(TestCase):
    def test_lost_negative_inside_relative_clause(self):
        for jp, zh, alt in [
            ("まだ読んでいない本", "已经读过的书", "还没读过的书"),
            ("使わない道具です", "用的工具。", "不用的工具。"),
            ("連絡が届かない人", "收到通知的人", "没收到通知的人"),
            ("知らない人だ", "认识的人", "不认识的人"),
        ]:
            issue = intent.deficit(jp, zh, [])
            self.assertEqual(issue[0], "negative")
            self.assertTrue(intent.reading_ok(jp, zh, alt, issue, [], "zh"))
            self.assertIsNone(intent.deficit(jp, alt, []))
            self.assertFalse(intent.reading_ok(jp, zh, "不是不认识的人", issue, [], "zh"))

    def test_not_all_nai_are_negative_assertions(self):
        for src in (
            "バスが来ないかもしれない",
            "使わないわけではない",
            "食べないといけない",
            "知らないことはない",
            "知らないわけがない",
            "飲まない？",
            "明日は行けないから",
            "読まないなら",
            "知らないんだ",
            "見ないでください",
            "時間が少ない日",
            "行かないの？",
            "急がないと",
            "使わないとき",
            "使わないかと聞いた",
        ):
            self.assertIsNone(intent.deficit(src, "知道能去吃，喝完看书使用工具。", []), src)
        self.assertIsNone(intent.deficit("知らない人", "陌生人", []))

    def test_manner_only_if_neighbour_was_copied(self):
        env = [("聞いて", "听清楚"), ("待って", "等我一下")]
        self.assertIsNone(intent.deficit("ゆっくり", "慢慢来。", env))
        self.assertIsNone(intent.deficit("ちゃんと", "照做。", []))
        issue = intent.deficit("ゆっくり", "等我一下", env)
        self.assertEqual(issue[0], "modifier")
        self.assertTrue(intent.recovered(issue, "ゆっくり", "等我一下", "慢慢来。"))
        self.assertFalse(intent.recovered(issue, "ゆっくり", "等我一下", "我会慢慢来。"))

    def test_bounded_interruptible_second_reading(self):
        rows = [[i, i + 1, "どこで待つ？", "等吗？"] for i in range(4)]
        values = [row[3] for row in rows]
        engine = Mock()
        engine.converter.convert.side_effect = str
        engine.ask.return_value = {"1": "在哪里等？"}

        def stage(cancel=lambda: False):
            return intent.reread(rows, values, [], [], engine, "zh", cancel, [2])

        self.assertEqual(stage(), ["在哪里等？"] * 2 + ["等吗？"] * 2)
        self.assertEqual(engine.ask.call_count, 2)
        self.assertEqual(values, ["等吗？"] * 4)
        self.assertEqual(engine.ask.call_args.args[1]["原句"], {"1": "どこで待つ？"})
        engine.ask.return_value = {"1": "错误", "2": "错位"}
        self.assertEqual(stage(), values)
        engine.ask.side_effect = OSError("closed")
        self.assertEqual(stage(), values)
        with self.assertRaises(contextual.Jumped):
            stage(lambda: True)
        engine.ask.side_effect = contextual.Jumped()
        with self.assertRaises(contextual.Jumped):
            stage()

    def test_repeated_question_resolves_only_the_missing_word(self):
        self.assertEqual(intent.shared_reading("要等吗？", ["要在哪里等？"]), "要在哪里等？")
        self.assertIsNone(intent.shared_reading("要等吗？", ["在哪里等他？", "你要在哪里等？"]))
        self.assertIsNone(intent.shared_reading("要等吗？", ["要在哪里等？", "要在哪儿等？"]))
        self.assertIsNone(intent.shared_reading("要等吗？", ["要在哪里等他？"]))
        self.assertTrue(intent.same_question("どこで待つ？", "どこで 待つ?"))
        self.assertFalse(intent.same_question("どこで待つ？", "どこで立つ？"))
        self.assertFalse(intent.same_question("まだ?", "まだ？"))
        self.assertFalse(intent.same_question("どこで待つ。", "どこで待つ？"))

    def test_local_repetition_no_call_and_no_contamination(self):
        engine = Mock()
        start = [0, 1, "どこで待つ？", "要等吗？"]
        rows = [start] + [[i, i + 0.6, "はい", "嗯"] for i in range(1, 5)]
        draft = [r[3] for r in rows]

        def run(end):
            return intent.reread(rows, draft, [], [end], engine, "zh", lambda: False, [0])

        end = [5, 6, start[2], "要在哪里等？"]
        self.assertEqual(run(end), [end[3]] + draft[1:])
        self.assertEqual(run([16, 17, *end[2:]]), draft)
        self.assertEqual(run([5, 6, "いつまで待つ？", end[3]]), draft)
        self.assertEqual(run([5, 6, start[2], "你要在哪里等？"]), draft)
        self.assertEqual(run([5, 6, start[2], "你要等吗？"]), draft)
        engine.ask.assert_not_called()

    def test_already_valid_draft_no_call(self):
        engine = Mock()
        source = [[0, 1, "誰が来たの？", "谁来了？"]]
        fixed = intent.reread(source, ["来了吗？"], [], [], engine, "zh", lambda: False, [2])
        self.assertEqual(fixed, ["谁来了？"])
        engine.ask.assert_not_called()
