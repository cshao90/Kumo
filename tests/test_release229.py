import json,sys,tempfile,threading,unittest,wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live,contextual as mt

class Captions(unittest.TestCase):
    def test_false_outros(self):
        noise=np.random.default_rng(229).normal(0,.003,48000).astype('f')
        for line in ('ご視聴、ありがとうございました！','ご視聴頂きましてありがとうございました',
                     'ご視聴いただきましてありがとうございました','最後までご視聴ありがとうございます',
                     '谢谢大家的观看！','感谢观看','感謝您的觀看','Thanks for watching.',
                     'Thank you very much for watching!','시청해 주셔서 감사합니다'):
            with self.subTest(line=line):
                self.assertTrue(mt.is_outro(line))
                self.assertEqual(live.clean_rows([[0,2,line]],'ja',noise,0),[])
        self.assertFalse(mt.is_outro('感谢您的观看'*120+'啦'))
        self.assertTrue(mt.is_outro('感谢您的观看'*120))
    def test_short_dialogue_around_false_positive(self):
        rows=[[3,3.2,'はい'],[3.25,4,'ご視聴'],[4.13,5.2,'ありがとうございました。'],[5.25,5.42,'うん']]
        self.assertEqual(live.clean_rows(rows,'ja',np.zeros(48000,'f'),3),[rows[0],rows[-1]])
        for line in ('えっ','ううん','ありがとうございました。','これは「ご視聴ありがとうございました」という意味です。'):
            self.assertEqual(live.clean_rows([[0,1,line]],'ja',None,0),[[0,1,line]])
    def test_farewell_timing(self):
        rows=[[25.32,25.5,'それではまた'],[26,26.18,'はい'],[28,29,'それではまた。']]
        self.assertEqual(live.clean_rows(rows,'ja',None,0),rows[1:])
    def test_outro_confirmation_preserves_timestamps(self):
        audio=np.ones(16000*4,'f')
        rows=[[21,23,'ご視聴ありがとうございました。']]
        with patch('faster_whisper.vad.get_vad_model',return_value=lambda x:np.ones(len(x)//512)):
            self.assertEqual(live.filter_outros(rows,audio,20,lambda a,b:False),[])
            self.assertEqual(live.filter_outros(rows,audio,20,lambda a,b:True),rows)
        self.assertEqual(live.filter_outros(rows,np.zeros_like(audio),20),[])
    def test_review_unsupported_translation(self):
        for src in ('見て！','ありがとう','視聴率が低いんです','ちょっと見て','どうしたの？'):
            t=object.__new__(mt.Translator)
            t.ask=Mock(return_value={'1':'感谢观看。'})
            self.assertEqual(t.translate([src],'ja',[],'',''),[mt.RAW+src])
        t.ask=Mock(side_effect=[{'1':'感谢观看。'},{'1':'看看。'}])
        self.assertEqual(t.translate(['見て！'],'ja',[],'',''),['看看。'])
        t.ask=Mock(return_value={'1':'感謝觀看。'})
        self.assertEqual(t.translate(['ご視聴ありがとうございました。'],'ja',[],'','',target='zh-Hant'),['感謝觀看。'])
        self.assertEqual(t.ask.call_count,1)
    def test_recall_invalidates_old_raw_cache(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'test.asr'
            f.write_text(json.dumps([[[0,2,'ご視聴ありがとうございました']],'','','ja',[0,2],'silero228']))
            self.assertIsNone(live.speech_record(f))
    def clip(self,seconds):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        video=base/'clip.wav'
        status=base/'status.json'
        status.with_suffix('.pos').write_text(f'0 1 {seconds} 0 1')
        with wave.open(str(video),'wb') as w:
            w.setparams((1,2,16000,0,'NONE','NONE'))
            w.writeframes(b'\x00\x04'*16000*seconds)
        return base,video,status
    def test_unrelated_speech_recovered(self):
        base,video,status=self.clip(5)
        model=Mock()
        info=Obj(duration_after_vad=2,language='ja')
        def line(text,start,end):
            return Obj(text=text,start=start,end=end,words=[],avg_logprob=-.1,no_speech_prob=.02)
        model.transcribe.side_effect=[([line('ご視聴ありがとうございました',1,3)],info),
            ([line('はい',.1,.4)],info),([line('はい',.1,.4)],info)]
        translator=Mock()
        translator.translate.side_effect=lambda lines,*args:lines
        def uncovered(audio,offset,lo,hi,rows):
            self.assertEqual(rows,[])
            return [(16000,48000)]
        with patch.object(live,'load_models',return_value=(model,translator)),patch.object(live,'outro_supported',return_value=True), \
                patch.object(live,'speech_gaps',side_effect=uncovered) as gaps:
            live.play(video,0,status,'ja',base,'turbo','original')
        gaps.assert_called_once()
        self.assertEqual(model.transcribe.call_args_list[0].kwargs['vad_parameters']['threshold'],.5)
        self.assertFalse(model.transcribe.call_args_list[1].kwargs['word_timestamps'])
        self.assertEqual(json.loads(status.read_text())['rows'],[[1.1,1.4,'はい']])
    def test_fixed_split_parallel_and_cache(self):
        base,video,status=self.clip(36)
        barrier=threading.Barrier(2,timeout=5)
        model=Mock()
        def infer(*args,**kw):
            if model.transcribe.call_count==2:barrier.wait()
            return [Obj(words=[],start=5,end=6,text='おはよう')],Obj(duration_after_vad=2,language='ja')
        model.transcribe.side_effect=infer
        t=Mock()
        def translate(lines,*args):
            self.assertIsNone(t.cuda)
            if t.translate.call_count==1:barrier.wait()
            return ['早上好']*len(lines)
        t.translate.side_effect=translate
        with patch.object(live.sys,'platform','win32'),patch.object(live,'gpu_ready',return_value=True), \
             patch.object(live,'translation_cuda',side_effect=AssertionError),patch.object(live,'low_memory',return_value=False), \
             patch.object(live,'cuda_runtime',return_value=(Mock(),'int8_float16')),patch.object(live,'check'), \
             patch.object(live,'load_speech',return_value=model) as load,patch.object(live,'speech_gaps',return_value=[]), \
             patch.object(live,'Translator',return_value=t),patch.object(live.Performance,'allowed',return_value=list(range(16))), \
             patch.object(live.Performance,'bind'):
            live.play(video,0,status,'ja',base,'turbo','zh','fast','gpu-asr')
            self.assertIn('cuda',load.call_args.args)
            self.assertTrue(json.loads(status.read_text())['parallel'])
            live.play(video,0,status,'ja',base,'turbo','en','fast','gpu-asr')
        self.assertEqual(model.transcribe.call_count,2)
        self.assertEqual(t.translate.call_count,4)
