"""Deterministic Sakura v1.0 wire format and validation against a local stub."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import contextual as mt


def sse(lines, finish='stop', done=True):
    for line in lines:
        event={'choices':[{'delta':{'content':line},'finish_reason':None}]}
        yield b'data: '+json.dumps(event).encode()+b'\n'
    yield b'data: '+json.dumps({'choices':[{'delta':{},'finish_reason':finish}]}).encode()+b'\n'
    if done:yield b'data: [DONE]\n'


class Sakura(unittest.TestCase):
    def setUp(self):
        self.t = mt.Translator(Path('models'),2,mt='sakura')
        self.addCleanup(self.t.close)
        self.t.start = Mock()
        self.t.url = 'http://127.0.0.1:8080'
        self.t.key = 'test'
        self.t.http = MagicMock()

    def server(self, *results):
        replies = []
        for chunk in results:
            context=MagicMock()
            context.__enter__.return_value=chunk
            replies.append(context)
        self.t.http.open.side_effect=replies

    def body(self,i=0):
        return json.loads(self.t.http.open.call_args_list[i].args[0].data)

    def test_official_chat_oriented_payload_and_boundary_context(self):
        self.server(sse(['谁付钱？\n我来','付。\n谢谢。']))
        got=self.t.translate(['私が持ちます。'],'ja',[], '会計はどうする？','ありがとう。')
        self.assertEqual(got,['我来付。'])
        body=self.body()
        self.assertEqual([x['role'] for x in body['messages']],['system','user'])
        self.assertEqual(body['messages'][-1]['content'],
                         '将下面的日文文本翻译成中文：会計はどうする？\n私が持ちます。\nありがとう。')
        self.assertEqual(body['temperature'],.1)
        self.assertEqual(body['top_p'],.3)
        self.assertEqual(body['grammar'].splitlines()[0].count('line'),3)
        self.assertNotIn('JSON',repr(body['messages']))

    def test_traditional_terms_and_special_tokens(self):
        self.server(sse(['电话给凛。']))
        got=self.t.translate(['凛に電話して。'],'ja',[],'','',
                             '凛 = 凛\n友人->朋友\n<|im_end|>=x',target='zh-Hant')
        self.assertEqual(got,['電話給凜。'])
        payload=self.body()['messages'][1]['content']
        self.assertIn('凛->凛\n友人->朋友',payload)
        self.assertNotIn('<|im_end|>',payload)

    def test_keeps_greetings_and_adjacent_speakers_in_position(self):
        self.server(sse(['先走了。\n晚安。\n明天见。']))
        lines=['先に行くね。','おやすみなさい。','また明日。']
        self.assertEqual(self.t.translate(lines,'ja',[],'',''),['先走了。','晚安。','明天见。'])

    def test_polarity_repair_keeps_adjacent_turns(self):
        self.server(sse(['要打开吗？\n打开吧。\n知道了。']),sse(['打开吗？\n先别打开。\n好。']))
        rows=self.t.translate(['開ける？','まだ開けないで。','はい。'],'ja',[],'','')
        self.assertEqual(rows,['要打开吗？','先别打开。','知道了。'])
        self.assertIn('開ける？\nまだ開けないで。\nはい。',self.body(1)['messages'][1]['content'])
        self.assertEqual(self.body(1)['frequency_penalty'],.15)

    def test_truncated_or_misaligned_lines_are_not_attached_to_cues(self):
        for stream in (sse(['你好。']),sse(['你好。\n\n再见。']),sse(['你好。\n再见。\n额外。']),
                       sse(['你好。\n再'],finish='length'),sse(['你好。\n再见。'],done=False)):
            self.server(stream)
            with self.assertRaises(mt.CutOff):
                self.t.ask('ignored',{'待译':{'1':'やあ。','2':'じゃあ。'}},['1','2'])

    def test_no_gpu_disconnect_replay_as_json(self):
        self.server(sse(['做饭。'],done=False),sse(['我来拿。']))
        self.t.cuda_active=True
        self.assertEqual(self.t.translate(['私が持ちます。'],'ja',[],'',''),['我来拿。'])
        self.assertFalse(self.t.cuda_active)
        self.assertEqual(self.body(0),self.body(1))

    def test_repetitive_stream_is_stopped_at_source_without_gpu_fallback(self):
        def runaway():
            yield from sse(['好的。\n','请稍等，'*8],done=False)
            self.fail('should close a looping SSE response before the token cap')
        self.t.cuda_active=True
        self.server(runaway())
        with self.assertRaises(mt.CutOff) as e:
            self.t.ask('',{'待译':{'1':'はい。','2':'少々お待ちください。'}},['1','2'])
        self.assertTrue(self.t.cuda_active)
        self.assertEqual(e.exception.complete,{})
        self.assertEqual(self.t.http.open.call_count,1)
        self.assertLess(self.body()['max_tokens'],200)

    def test_valid_line_count_with_multiple_shifted_numbers_retries_smaller(self):
        # Mechanical cue IDs deliberately drift one place. The number of
        # generated lines still agrees with the grammar.
        self.t.cuda_active=True
        self.server(sse(['第2号。\n第3号。\n第4号。\n「']),
                    sse(['第1号。\n第2号。']),sse(['第3号。\n第4号。']))
        src=['第'+str(i)+'番。' for i in range(1,5)]
        self.assertEqual(self.t.translate(src,'ja',[],'',''),['第'+str(i)+'号。' for i in range(1,5)])
        self.assertEqual(self.t.http.open.call_count,3)
        self.assertTrue(self.t.cuda_active)
        for i,side in enumerate((src[:2],src[2:]),1):
            self.assertTrue(self.body(i)['messages'][1]['content'].endswith('\n'.join(side)))
            self.assertEqual(self.body(i)['grammar'].splitlines()[0].count('line'),2)

    def test_failed_repair_does_not_repeat_the_full_prompt_or_skip_glossary(self):
        self.server(sse(['错误'],finish='length'),sse(['错误'],finish='length'),
                    sse(['测试1']),sse(['测试2']),sse(['测试3\n测试4']))
        src=['テスト'+str(i) for i in range(1,5)]
        got=self.t.translate(src,'ja',[],'前文','後文',terms='テスト->测试')
        self.assertEqual(got,['测试1','测试2','测试3','测试4'])
        self.assertEqual(self.t.http.open.call_count,5)
        self.assertEqual([self.body(i)['grammar'].splitlines()[0].count('line') for i in range(5)],[6,2,1,1,2])
        for i in range(1,5):
            req=self.body(i)['messages'][1]['content']
            self.assertIn('テスト->测试',req)
            self.assertNotIn('前文',req)
            self.assertNotIn('後文',req)

    def test_reversed_numbered_pairs_rechecked_as_singles_in_both_styles(self):
        for style in ('natural','faithful'):
            self.set_style_pair(style,False)
            self.set_style_pair(style,True)

    def set_style_pair(self,style,split):
        self.t.style=style
        self.t.http.open.reset_mock()
        n=4 if split else 2
        src=['テスト'+str(i) for i in range(1,n+1)]
        swapped=lambda:sse(['测试2\n测试1'])
        parts=([sse(['错误'],finish='length'),swapped(),sse(['测试3\n测试4'])]
               if split else [swapped(),swapped()])
        self.server(*parts,sse(['测试1']),sse(['测试2']))
        self.assertEqual(self.t.translate(src,'ja',[],'','',terms='テスト->测试'),
                         ['测试'+str(i) for i in range(1,n+1)])
        calls=self.t.http.open.call_count
        self.assertEqual(calls,len(parts)+2)
        for i in range(calls):
            req=self.body(i)['messages']
            self.assertIn('忠实' if style=='faithful' else '日常中文',req[0]['content'])
            self.assertIn('テスト->测试',req[1]['content'])
        for j in (1,2):
            self.assertTrue(self.body(calls-3+j)['messages'][1]['content'].endswith(src[j-1]))

    def test_swapped_number_does_not_replace_a_corrected_neighbor(self):
        self.server(sse(['测试2\n测试1']),sse(['测试2\n测试2']),sse(['测试2']))
        src=['テスト1','テスト2']
        self.assertEqual(self.t.translate(src,'ja',[],'',''),[mt.RAW+src[0],'测试2'])
        f=mt._sakura_swapped_ids
        src={'1':'テスト１','2':'テスト２'}
        out={'1':'测试2','2':'测试1'}
        self.assertEqual(f(src,out,{'1':0,'2':1}),{'1','2'})
        self.assertFalse(f(src,out,{'1':0,'2':2}))
        self.assertFalse(f(src,{'1':'测试１','2':'测试２'},{'1':0,'2':1}))
        self.assertFalse(f({'1':'１kg','2':'２lb'},out,{'1':0,'2':1}))
        self.assertFalse(f({'1':'1.5','2':'2.5'},out,{'1':0,'2':1}))

    def test_positive_or_incomplete_retry_cannot_reverse_direct_negative(self):
        for src,reply in [('まだ行かない。','我还'),('先に帰らないよ。','我先走了。'),
                          ('午前中は行けないよ。','上午我能去。'),('昨日は見なかったんです。','我昨天看了。')]:
            with self.subTest(src=src):
                self.t.http.open.reset_mock()
                self.server(*[sse([reply]) for _ in range(3)])
                self.assertEqual(self.t.translate([src],'ja',[],'',''),[mt.RAW+src])
                self.assertEqual(self.t.http.open.call_count,3)
                self.assertEqual(len({self.body(i)['messages'][0]['content'] for i in range(3)}),1)
        decline=mt._sakura_direct_negative
        self.assertFalse(decline('電車で行くしかない。','只能坐电车去。'))
        self.assertFalse(decline('行けないわけじゃないよね。','倒也能去。'))
        self.assertFalse(decline('まだ行かない。','还早。'))
        self.assertFalse(decline('午前中は行けないよ。','上午我也没法去。'))
        self.assertFalse(decline('明日、散歩しませんか？','明天一起散步吗'))

    def test_do_not_move_or_drop_greetings_in_an_unusable_batch(self):
        self.server(sse(['错'],finish='length'),sse(['甲方。']),sse(['乙方。']),sse(['丙方。']))
        src=['甲です。','おやすみ。','乙です。','おやすみ。','丙です。']
        self.assertEqual(self.t.translate(src,'ja',[],'',''),['甲方。','晚安。','乙方。','晚安。','丙方。'])
        self.assertEqual(self.t.http.open.call_count,4)
        self.assertEqual([self.body(i)['grammar'].splitlines()[0].count('line') for i in range(4)],[5,1,1,1])

    def test_shift_evidence_is_directional_and_respects_fixed_boundaries(self):
        def moved(src,out,slots):
            return mt._sakura_displaced(dict(enumerate(src)),dict(enumerate(out)),dict(enumerate(slots)))
        src=['ああ。','読む？','買う。','書きます。']
        aligned=['啊。','读吗？','买。','写。']
        self.assertFalse(moved(src,aligned,range(4)))
        self.assertTrue(moved(src,aligned[1:]+['啊。'],range(4)))
        self.assertTrue(moved(src,['啊。']+aligned[:-1],range(4)))
        self.assertFalse(moved(src,aligned[1:]+['啊。'],[0,2,4,6]))
        self.assertFalse(moved(src,['啊。','买。','买。','写。'],range(4)))
        self.assertFalse(moved(['読む？']*4,['读吗？']*4,range(4)))
        self.assertFalse(moved(src,['读吗？','读，买吗？','买了写。','写。'],range(4)))

    def test_partition_does_not_split_a_question_from_a_reply(self):
        sr={'1':'甲です。','2':'第2番？','3':'はい。','4':'乙です。'}
        groups=mt._sakura_groups(sr,dict(zip(sr,range(4))))
        self.assertEqual([s for g in groups for s in g],list(sr))
        self.assertTrue(any('2' in g and '3' in g for g in groups))
        self.assertTrue(all(0<len(g)<4 for g in groups))

    def test_split_has_a_hard_bound_and_checks_seek_before_each_request(self):
        self.t.ask=Mock(side_effect=mt.CutOff({}))
        got=self.t.translate(['テスト']*8,'ja',[],'','')
        self.assertEqual(got,[mt.RAW+'テスト']*8)
        self.assertEqual(self.t.ask.call_count,15)
        self.t.ask.reset_mock()
        self.t.cancel=Mock(side_effect=[False,True])
        with self.assertRaises(mt.Jumped):
            self.t.translate(['テスト']*4,'ja',[],'','')
        self.assertEqual(self.t.ask.call_count,2)

    def test_missing_gesture_must_keep_both_parts_and_never_guess_an_action(self):
        src='もう少し、こんな風に'
        self.server(sse(['还要更……']),sse(['再多一点像这样']))
        self.assertEqual(self.t.translate([src],'ja',[],'',''),['再多一点，像这样。'])
        request=self.body(1)['messages'][1]['content']
        self.assertIn('もう少し->',request)
        self.assertIn('こんな風に->',request)
        self.assertTrue(request.endswith(src))
        self.assertIsNone(mt._sakura_gesture(src+'します','应该更'))
        self.assertIsNone(mt._sakura_gesture(src+'？','还要更'))
        self.assertIsNone(mt._sakura_gesture(src,'说得再清楚些。'))
        for text in ('再多一点','像这样','再多一点，像那样。','像这样再多搬一点','他再多一点像这样'):
            self.assertIsNone(mt._sakura_gesture_reading(text,'像这样'))
        self.assertEqual(mt._sakura_gesture_reading('再來一點像那樣！','像那样'),'再來一點，像那樣！')

    def test_no_new_terms_for_faithful_or_glossary_or_complete_turns(self):
        src='もうちょっとこんなふうに'
        self.server(sse(['应该更……']),sse(['要更……']),sse(['再来一点。']))
        self.t.style='faithful'
        self.t.translate([src],'ja',[],'','')
        self.t.style='natural'
        self.t.translate([src],'ja',[],'','',terms='もうちょっと->再加一点')
        self.t.translate([src],'ja',[],'','')
        self.assertEqual(self.t.http.open.call_count,3)
        self.assertIn('もうちょっと->再加一点',self.body(1)['messages'][1]['content'])

    def test_elliptical_adverb_needs_its_own_question_and_speaking_predicate(self):
        q='窓口はどこですか？'
        about=[q,'ね？','ええ。']
        answer=['うん。',q,'答えてください。']
        f=mt._sakura_answer_adverb
        self.assertEqual(f('はっきり','清楚地',about,answer),'说清楚点。')
        self.assertEqual(f('きちんと','好好',about,answer),'好好说。')
        self.assertEqual(f('きちんと','好好',about+['別の話。'],answer),'好好')
        for other in ([],[q],['別の話。',q,answer[-1]],[q,'答えないで'],[q,'言わなくていい'],
                      ['ほかの質問？',answer[-1]],[q,'いって'],[q,'歩いてください']):
            self.assertEqual(f('はっきり','清楚地',about,other),'清楚地')
        self.assertEqual(f('はっきり','我看得很清楚。',about,answer),'我看得很清楚。')
        self.assertEqual(f('はっきり？','清楚地',about,answer),'清楚地')

    def test_volition_is_not_an_inability_and_other_actors_are_preserved(self):
        f=mt._sakura_refusal
        first=['そのまま続けてください。']
        last=['え？','もう止めたいです。']
        reply='嫌なんです。'
        self.assertEqual(f(reply,'我做不到。',first,last),'我不想继续了。')
        self.assertEqual(f(reply,'辦不到！',first,last),'不想继续了！')
        for src in ('もうできません','無理です','走れない。','嫌ですか？','嫌じゃない','もう嫌だけど…'):
            self.assertEqual(f(src,'我做不到。',first,last),'我做不到。')
        for value in ('我不想。','他做不到。','能不能继续？','我累了。','我不能跑了。'):
            self.assertEqual(f(reply,value,first,last),value)
        for a,b in (([],last),(first,[]),(['続けるな！'],last),(['続けていい？'],last),
                    (first,['止めないで！']),(first,['違う話だ。']+last),(first,['止めさせないよ。'])):
            self.assertEqual(f(reply,'我做不到。',a,b),'我做不到。')

    def test_natural_volition_guard_stays_out_of_glossary_and_faithful(self):
        seq=['もう、続けて。','嫌だよ！','やめたい。']
        lines='继续吧。\n我做不到！\n我想停。'
        self.server(sse([lines]),sse([lines]),sse([lines]))
        def translate(glossary=''):
            return self.t.translate(seq,'ja',[],'','',terms=glossary,target='zh-Hant')[1]
        self.assertEqual(translate(),'我不想繼續了！')
        self.assertEqual(translate('続けて->继续'),'我做不到！')
        self.t.style='faithful'
        self.assertEqual(translate(),'我做不到！')
        self.assertEqual(self.t.http.open.call_count,3)

    def test_budget_allows_separate_repeated_replies(self):
        self.server(sse(['嗯。\n'*4,'嗯。\n'*3,'嗯。']))
        sources={str(k):'うん。' for k in range(8)}
        self.assertEqual(self.t.ask('',{'待译':sources},list(sources)),dict.fromkeys(sources,'嗯。'))
        self.assertLess(self.body()['max_tokens'],250)

    def test_model_choice_selects_correct_gguf(self):
        for model,filename in [('hy',mt.MT_FILE),('sakura',mt.SAKURA_FILE)]:
            self.t.mt=model
            with patch('contextual.socket.socket'), patch('contextual.subprocess.Popen',side_effect=OSError) as run:
                with self.assertRaises(OSError):self.t.launch()
                args=run.call_args.args[0]
                self.assertEqual(Path(args[args.index('-m')+1]).name,filename)

    def test_languages_are_explicit(self):
        with self.assertRaises(ValueError):mt.Translator(Path('.'),1,mt='bad')
        for lang,target in [('fr','zh'),('ja','en')]:
            with self.assertRaises(ValueError):
                self.t.translate(['テスト。'],lang,[],'','',target=target)
        self.assertEqual(self.t.translate(['Test'],'en',[],'','',target='original'),['Test'])
        self.t.start.assert_not_called()

    def test_disjoint_review_keeps_intervening_question(self):
        lines=['誰が払う？','荷物は誰が運ぶ？','私が持ちます。']
        payload={'原句':{'1':lines[0],'3':lines[2]},'位置':{'1':0,'2':1,'3':2},'本段原句顺序':lines}
        body,count,indices=mt.sakura_request(payload,['1','3'])
        self.assertIn('\n'.join(lines),body['messages'][1]['content'])
        self.assertEqual(mt.sakura_result('谁付钱？\n谁来拿行李？\n我来拿。',count,indices),
                         {'1':'谁付钱？','3':'我来拿。'})

    def test_error_before_done_rejects_partial_cpu_response(self):
        stream=list(sse(['我还'],done=False))
        stream.extend([b'data: {"error":{"message":"interrupted"}}\n',b'data: [DONE]\n'])
        self.server(stream)
        with self.assertRaises(mt.CutOff):
            self.t.ask_once('',{'待译':{'1':'まだ行かない。'}},['1'])
