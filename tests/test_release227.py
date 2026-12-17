import json,sys,unittest,tempfile,wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as mt,live

class Dialogue(unittest.TestCase):
    def test_loop_guard(self):
        self.assertEqual(mt.shorten_loop('待って、待って！'),'待って、待って！')
        self.assertEqual(mt.shorten_loop('1000000000'),'1000000000')
        self.assertEqual(mt.shorten_loop('先听我说。'+'来吧、'*8+'来吧。走吧！'),'先听我说。来吧、来吧。走吧！')
        self.assertTrue(mt.bad_line('zh','待って','待って。'))
        self.assertTrue(mt.bad_line('zh','お願い','译文：拜托了。'))
    def test_isolate_loop_and_keep_other_line(self):
        t=object.__new__(mt.Translator)
        t.ask=Mock(side_effect=[{'场景':'对话','1':'来吧、'*7,'2':'稍等。'},{'1':'来吧、'*8},{'1':'过来一下。'}])
        self.assertEqual(t.translate(['こっちに来て。','ちょっと待って。'],'ja',[],'',''),['过来一下。','稍等。'])
        self.assertEqual([c.args[2] for c in t.ask.call_args_list],[['1','2'],['1'],['1']])
    def test_retry_loop_never_displayed(self):
        t=object.__new__(mt.Translator)
        t.ask=Mock(return_value={'场景':'答话','1':'来吧、'*9})
        self.assertEqual(t.translate(['何？'],'ja',[],'',''),[mt.RAW+'何？'])
    def test_cross_batch_echo(self):
        t=object.__new__(mt.Translator)
        t.ask=Mock(side_effect=[{'场景':'问答','1':'马上就到。'},{'1':'再等一下。'}])
        out=t.translate(['待って'],'ja',[[0,1,'すぐ着く','马上就到！']],'すぐ着く','')
        self.assertEqual(out,['再等一下。'])
        self.assertEqual(t.ask.call_args_list[0].args[1]['前文'],'')
    def test_japanese_tense_and_numbers(self):
        self.assertTrue(mt.check_meaning('まだ出発しない。','还没有出发。'))
        self.assertFalse(mt.check_meaning('まだ出発していない。','还没有出发。'))
        self.assertTrue(mt.check_meaning('３人です。','有5个人。'))
        self.assertFalse(mt.check_meaning('３人です。','有3个人。'))
        self.assertTrue(mt.check_meaning('行きません。','我去。'))
        t=object.__new__(mt.Translator)
        t.ask=Mock(side_effect=[{'场景':'约定','1':'还没走。'},{'1':'暂时不走。'}])
        self.assertEqual(t.translate(['まだ行かない。'],'ja',[],'もう行くの？','少し待って。'),['暂时不走。'])
        self.assertIn('时态核对',t.ask.call_args.args[1])
    def test_turns(self):
        def render(one,two,pause=.12):
            samples=np.arange(4800)/live.RATE
            audio=np.r_[np.sin(samples*one*2*np.pi),np.zeros(round(pause*live.RATE)),np.sin(samples*two*2*np.pi)]
            seg=Obj(words=[Obj(start=0,end=.30,word='行く'),Obj(start=.30+pause,end=.60+pause,word='まだ')])
            return [r[2] for r in live.phrases([seg],0,0,1,audio)]
        self.assertEqual(render(122,235),['行く','まだ'])
        self.assertEqual(render(122,128),['行くまだ'])
        self.assertEqual(render(122,235,.01),['行くまだ'])
        seg=Obj(words=[Obj(start=0,end=.25,word='行く？'),Obj(start=.25,end=.5,word='うん')])
        self.assertEqual(len(list(live.phrases([seg],0,0,1))),2)
    def test_more_than_two_gaps(self):
        hits=[dict(start=16000*i,end=16000*i+4000) for i in (1,2,4,6)]
        with patch('faster_whisper.vad.get_speech_timestamps',return_value=hits):
            self.assertEqual(len(live.speech_gaps(np.ones(8*16000,dtype='f'),0,0,8,[])),4)
    def test_old_speech_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'slot'
            f.write_text(json.dumps([[[0,1,'x']],'','','ja',[0,2],'recall1']))
            self.assertIsNone(live.speech_record(f))
    def test_vram(self):
        with patch.object(live,'vram_available',side_effect=[10*1024**3,7*1024**3,OSError('driver')]):
            self.assertTrue(live.dual_ready(Path('.'),'turbo'))
            self.assertFalse(live.dual_ready(Path('.'),'turbo'))
            self.assertFalse(live.dual_ready(Path('.'),'asr'))
    def test_both_devices_and_recognition_retry(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);status=base/'job.json';video=base/'clip.wav'
            with wave.open(str(video),'wb') as w:
                w.setparams((1,2,16000,0,'NONE','NONE'))
                w.writeframes(b'\x00\x03'*48000)
            status.with_suffix('.pos').write_text('0 1 3 0 1')
            info=Obj(language='ja',duration_after_vad=2,language_probability=.99)
            model=Mock()
            model.transcribe.side_effect=[([Obj(words=[],start=.2,end=1,text='来て、'*10)],info),
                ([Obj(words=[],start=.2,end=1,text='待って',no_speech_prob=.1,avg_logprob=-.2)],info)]
            tr=Mock();tr.translate.return_value=['等一下。']
            with patch.object(live.sys,'platform','win32'),patch.object(live,'gpu_ready',return_value=True), \
                 patch.object(live,'dual_ready',return_value=True),patch.object(live,'translation_cuda',return_value=('exe','lib')), \
                 patch.object(live,'check'),patch.object(live,'cuda_runtime',return_value=(Mock(),'int8_float16')), \
                 patch.object(live,'load_speech',return_value=model) as load,patch.object(live,'Translator',return_value=tr), \
                 patch.object(live,'speech_gaps',return_value=[(0,2*16000)]):
                live.play(video,0,status,'ja',base,'turbo','zh','fast','gpu-both')
            self.assertEqual(tr.cuda,('exe','lib'))
            self.assertIn('cuda',load.call_args.args)
            self.assertEqual(tr.translate.call_args.args[0],['待って'])
            self.assertEqual(json.loads(status.read_text())['rows'],[[.2,1,'等一下。']])
