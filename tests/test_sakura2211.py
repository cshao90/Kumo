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
