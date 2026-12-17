"""Unit tests for the two isolated editor passes. No downloaded weights."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as mt

class Proof(unittest.TestCase):
    def setUp(self):
        self.m=mt.Translator(Path('models'),2)
        self.addCleanup(self.m.close)
        self.rows=[[0,1,'Have you got an umbrella?','你有带伞吗？'],[1,3,'No umbrella.','没有带。']]
    def edit(self,mo=None,judge=None,terms='',target='zh',before=(),after=()):
        self.m._editor_call=Mock(side_effect=[mo or {'1':'带伞了吗？','2':'没带。'},judge or {'2':'1'}])
        return self.m.proofread(self.rows,'en',list(before),list(after),terms,target,lambda:False)

    def test_fragment_repair_needs_source_evidence(self):
        draft='那么，请再稍微在这里。'
        for src in ['ここに来て。','そこにいて。','もう少しそこにいて。']:
            self.assertEqual(mt.spoken_zh(src,draft,'ja','zh'),draft)
        self.assertEqual(mt.spoken_zh('じゃ、もう少しここにいて。',draft,'ja','zh'),'那请在这里再待一会儿吧。')
        self.assertEqual(mt.spoken_zh('ちょっと待って。','请稍微等待。','ja','zh'),'请稍等一下。')
        self.assertEqual(mt.spoken_zh('何してるの？','你正在做什么事情？','ja','zh'),'你在干什么？')

    def test_non_japanese_blind_then_source_check(self):
        text,state=self.edit(terms='駅=车站',before=[[0,1,'Raining.','下雨了。']],after=[[3,4,'Here.','用这把吧。']])
        self.assertEqual((text,state),(['你有带伞吗？','没带。'],'reviewed'))
        a,b=self.m._editor_call.call_args_list
        blind=str(a.args[0]['messages'])
        for part in ['你有带伞吗？','没有带。','下雨了。','用这把吧。']:self.assertIn(part,blind)
        for part in ['Have you got an umbrella?','Raining.','Here.','車站','駅','车站']:self.assertNotIn(part,blind)
        for part in ['No umbrella.','Raining.','Here.','没有带。','没带。','车站']:self.assertIn(part,str(b.args[0]))
        self.assertEqual(b.args[1],['2'])
        self.assertEqual(self.rows[1][3],'没有带。')

    def test_verifier_can_reject_all_changes(self):
        self.assertEqual(self.edit(judge={'2':'0'})[0],['你有带伞吗？','没有带。'])
        self.assertEqual(self.edit({'1':'=','2':'='})[0],['你有带伞吗？','没有带。'])
        self.assertEqual(self.m._editor_call.call_count,1)

    def test_invariants_before_verifier(self):
        for s,a,b in [
          ('ありがとう。','谢谢。','谢谢观看。'),('いらない','不需要。','需要。'),
          ('寝た？','睡了吗？','睡了。'),('走って','跑吧。','跑吧跑吧跑吧跑吧'),
          ('触っちゃだめ','不要碰。','别不碰。'),('約3時間','约3小时','约5小时'),
          ('明日は休み','明天放假。','今天放假。'),('今ここにいるよ。','在这里。','他在这里。'),
          ('佐藤さんです','是佐藤。','是田中。'),('おやすみ','晚安。','晚安，请慢用。'),
          ('来る？','要来吗？','要去吗？'),('昨日です','是昨天。','是今天。')]:
            with self.subTest(original=s):
                self.assertFalse(mt._edit_allowed(s,a,b,'ja','zh',''))
        self.assertFalse(mt._edit_allowed('駅で','在火车站。','在车站。','ja','zh','駅=火车站'))

    def test_unknown_cue_or_raw_is_untouched(self):
        self.rows[1][3]=mt.RAW+'No umbrella.'
        self.assertEqual(self.edit()[1],'fallback')
        self.m._editor_call.assert_not_called()

    def test_refuse_renumbered_partial_or_extra_lines(self):
        keys=['1','2']
        self.assertEqual(mt._read_proof('1|好。\n2|=',keys),{'1':'好。','2':'='})
        for v in ['2|好。\n1|=', '1|是\n1|另一句','1|好','1|\n2|＝','1|序号|值\n2|=','1|x\n2|y\n3|z']:
            with self.assertRaises(mt.CutOff):mt._read_proof(v,keys)

    def test_interruption_and_malformed_editor_do_not_trigger_cuda_failover(self):
        self.m.cuda_active=True
        self.m._editor_call=Mock(side_effect=mt.Jumped)
        with self.assertRaises(mt.Jumped):self.m.proofread(self.rows,'en',[],[],'','zh',lambda:True)
        for err in [mt.CutOff({}),TimeoutError(),ConnectionResetError()]:
            self.m._editor_call=Mock(side_effect=err)
            self.assertEqual(self.m.proofread(self.rows,'en',[],[],'','zh',lambda:False)[1],'fallback')
            self.assertTrue(self.m.cuda_active)

    def test_cancel_while_waiting_for_response_headers(self):
        import threading,time
        blocked,closed=threading.Event(),threading.Event()
        def response():
            blocked.set()
            closed.wait(2)
            raise ConnectionResetError()
        connection=Mock()
        connection.getresponse.side_effect=response
        connection.sock.shutdown.side_effect=lambda how:closed.set()
        self.m.url='http://127.0.0.1:1'
        self.m.key='test'
        self.m.start=Mock()
        self.m.cuda_active=True
        with patch.object(mt,'HTTPConnection',return_value=connection):
            start=time.monotonic()
            with self.assertRaises(mt.Jumped):
                self.m.proofread(self.rows,'en',[],[],'','zh',blocked.is_set)
            self.assertLess(time.monotonic()-start,1.5)
            self.assertTrue(closed.is_set() and self.m.cuda_active)
            self.m.start.assert_called_once()

    def test_keep_traditional_chinese(self):
        self.rows[1][3]='沒有帶。'
        self.assertEqual(self.edit(target='zh-Hant')[0][1],'沒帶。')

    def test_speech_and_translation_styles(self):
        for name in ['hy','sakura']:
            self.m.mt=name
            wire=[]
            def request(prompt,material,keys):
                body=(mt.hy_request(prompt,material,keys) if name=='hy' else mt.sakura_request(material,keys)[0])
                wire.append(str(body['messages']))
                return {'1':'走吧。'}
            self.m.ask=request
            for style in ['natural','faithful']:
                self.m.style=style
                self.m.translate(['出発しよう'],'ja',[],'','')
            self.assertIn('日常',wire[0])
            self.assertIn('忠实',wire[1])

if __name__=='__main__':unittest.main()
