"""Japanese context and validation regressions. All dialogue is written for these tests.
Scripted replies isolate the review policy from model availability and sampling.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import contextual as mt


class JapaneseDialogue(unittest.TestCase):
    def setUp(self):
        self.t = object.__new__(mt.Translator)
        self.t.cancel = lambda: False

    def test_missed_negatives_and_questions_need_review(self):
        for src, incorrect in (
            ('先に帰らないよ。', '我先走了。'),
            ('昨日は見なかったんです。', '我昨天看了。'),
            ('入らないでください。', '请进来。'),
            ('今は渡さないでね。', '现在交给他吧。'),
            ('明日も来る？', '明天还来。'),
            ('「ここで待つ？」', '在这里等。'),
        ):
            with self.subTest(src=src):
                self.assertTrue(mt.check_meaning(src, incorrect))

    def test_lexical_endings_and_valid_questions_do_not_trigger_retries(self):
        for src, valid in (
            ('足元が危ないよ！', '当心脚下！'),
            ('残りは少ない。', '只剩一点了。'),
            ('今夜は戻らなければならない。', '今晚得回去。'),
            ('電車で行くしかない。', '只能坐电车去。'),
            ('知らないこともない。', '倒也知道一点。'),
            ('明日、散歩しませんか？', '明天一起散步吗'),
            ('先に出発する？', '要不要先出发'),
            ('どこに置いた？', '放哪儿了'),
            ('勝手に決めないで。', '别擅自决定。'),
            ('先に行かないで。', '別先走。'),
            ('植物も死ぬ。', '植物也会死。'),
        ):
            with self.subTest(src=src):
                self.assertFalse(mt.check_meaning(src, valid))

    def test_review_only_wrong_turn_then_check_repaired_polarity(self):
        self.t.ask = Mock(side_effect=[
            {'1':'我先去吧。', '2':'我跟你一起去。', '3':'我等你。'},
            {'2':'我和你去。'},
            {'2':'我不跟你去。'},
        ])
        lines = ['先に行くね。', '一緒には行かないよ。', '待ってるね。']
        out = self.t.translate(lines, 'ja', [], '', '')
        self.assertEqual(out, ['我先去吧。', '我不跟你去。', '我等你。'])
        self.assertEqual([a.args[2] for a in self.t.ask.call_args_list],
                         [['1','2','3'], ['2'], ['2']])
        retry = self.t.ask.call_args.args[1]
        self.assertEqual(retry['前一句'], lines[0])
        self.assertEqual(retry['后一句'], lines[2])

    def test_repeatedly_reversed_prohibition_keeps_only_that_turn_in_japanese(self):
        self.t.ask = Mock(side_effect=[
            {'1':'请开门。', '2':'我在外面等。'},
            {'1':'把门打开。'},
            {'1':'请打开门。'},
        ])
        lines = ['ドアを開けないでください。', '外で待っています。']
        out = self.t.translate(lines, 'ja', [], '', '')
        self.assertEqual(out, [mt.RAW+lines[0], '我在外面等。'])

    def test_final_retry_keeps_history_without_inheriting_wrong_speaker(self):
        history = [[2, 4, '私が予約します。', '不可靠的旧译名']]
        self.t.ask = Mock(side_effect=[
            {'1':'我来确认。'}, {'1':'我确认。'}, {'1':'我不负责确认。'},
        ])
        out = self.t.translate(['私は確認しません。'], 'ja', history, '', '受付に聞いて。')
        self.assertEqual(out, ['我不负责确认。'])
        self.assertEqual(self.t.ask.call_args.args[1]['前一句'], history[0][2])
        for call in self.t.ask.call_args_list:
            self.assertNotIn(history[0][3], repr(call.args[1]))

    def test_instructions_terms_and_turn_order_reach_the_model(self):
        for target in ('简体中文','繁體中文'):
            with self.subTest(target=target):
                instruction = '只翻译指定的台词，保留两个人的称呼。'
                data = {'原文语言':'日语', '目标语言':target, '上文原句':['電話が鳴った。'],
                        '前文':'誰から？', '待译':{'1':'マルティナさんだよ。'},
                        '下文线索':'代わって。', '指定译名':'マルティナ＝玛蒂娜'}
                body = mt.hy_request(instruction, data, ['1'])['messages'][0]['content']
                self.assertIn(instruction, body)
                self.assertIn(data['指定译名'], body)
                positions = [body.index(turn) for turn in
                             ('電話が鳴った。','誰から？','マルティナさんだよ。','代わって。')]
                self.assertEqual(positions, sorted(positions))

    def test_greeting_breaks_two_similar_turns(self):
        self.t.ask = Mock(return_value={'1':'明天见。', '2':'明天见。'})
        lines = ['また明日。', 'おやすみなさい！', 'じゃ、また明日。']
        out = self.t.translate(lines, 'ja', [], '', '')
        self.assertEqual(out, ['明天见。', '晚安。', '明天见。'])
        self.t.ask.assert_called_once()
        self.assertEqual(self.t.ask.call_args.args[1]['本段原句顺序'], lines)

    def test_only_standalone_greetings_bypass_translation(self):
        self.t.ask = Mock(return_value={'1':'明天休息嗎？'})
        out = self.t.translate(['おやすみなさい。','明日はお休みですか？','召し上がれ。'],
                               'ja', [], '', '', target='zh-Hant')
        self.assertEqual(out, ['晚安。','明天休息嗎？','請慢用。'])
        self.assertEqual(self.t.ask.call_args.args[1]['待译'], {'1':'明日はお休みですか？'})

    def test_name_in_an_otherwise_translated_introduction(self):
        self.t.ask = Mock(return_value={'1':'初次见面，我是ミナ。','2':'大家好，我叫くるみ！'})
        lines = ['初めまして、ミナです。','はじめまして くるみと申します！']
        self.assertEqual(self.t.translate(lines, 'ja', [], '', ''),
                         ['初次见面，我是ミナ。','大家好，我叫くるみ！'])
        self.t.ask.assert_called_once()
        self.assertTrue(mt.preserves_name(lines[0],'初次見面，我是ミナ。'))

    def test_do_not_pass_an_invented_name_or_untranslated_text(self):
        for src, output in [('はじめまして ミナです','初次见面，我是ミカ。'),
                            ('はじめまして ミナです','初次见面，我是ミナです。'),
                            ('はじめまして ミナです','初次见面，我是ミナ，明天再见。'),
                            ('はじめまして ミナですか？','你好，我是ミナ。'),
                            ('明日はミナです','你好，我是ミナ。')]:
            self.assertFalse(mt.preserves_name(src,output))
            self.t.ask = Mock(return_value={'1':output})
            result = self.t.translate([src], 'ja', [], '', '')[0]
            self.assertIn(mt.RAW,result)
            self.assertNotEqual(result,output)

    def test_unsupported_reunion_and_unresolved_names_remain_retryable(self):
        import live
        self.t.ask = Mock(return_value={'1':'初次见面，好久不见了。'})
        src='はじめまして、積んだもんです'
        result=self.t.translate([src], 'ja', [], '', '')[0]
        self.assertEqual(result,'初次见面。'+mt.RAW+'積んだもんです')
        self.assertFalse(live.valid_slot([[.1, .9, src, result]], [0, 1], 'ja', 4))
        self.t.ask = Mock(return_value={'1':'初次见面，好久不见了。'})
        self.assertEqual(self.t.translate(['初めまして。あれ、久しぶり！'], 'ja', [], '', ''),
                         ['初次见面，好久不见了。'])

    def test_doubled_causative_only_in_short_exhortations(self):
        self.t.ask = Mock(return_value={'1':'让我们让孩子先睡吧。','2':'让我们让路吧。'})
        self.assertEqual(self.t.translate(['子供を先に寝かせましょう。','道をあけましょう。'],
                                          'ja', [], '', ''), ['让孩子先睡吧。','让路吧。'])
        self.assertEqual(mt.polish_japanese('彼を休ませましょう！','讓我們讓他休息吧！'),'讓他休息吧！')
        for src, output in [('私たちで彼を説得しましょう。','让我们让他改变主意吧。'),
                            ('先生が言った。','让我们让他先走吧。'),
                            ('行きましょう。','让我们走吧。')]:
            self.assertEqual(mt.polish_japanese(src,output),output)


if __name__ == '__main__':
    unittest.main()
