import json,os,sys,tempfile,threading,unittest,wave,shutil
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as Obj
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live
class Stream(unittest.TestCase):
    def test_schedule_and_threads(self):
        self.assertEqual(list(live.schedule(188,400,True,34)),list(range(10,400))+list(range(10)))
        self.assertEqual(live.choose_slot((18.2,False,128,4),8,{1:{'limits':[18.5,36]}}),0)
        for n in range(1,80):
            s,t,parallel=live.allocation(True,False,n)
            self.assertEqual((s,t),(n,n))
            for paused in (True,False):
                a,b=live.Performance.plan(list(range(n)),paused,True,True,True)
                if parallel:self.assertLessEqual(len(a)+len(b),n)
                self.assertLessEqual(max(len(a),len(b)),n)
            self.assertEqual(parallel,n>=6)
            self.assertFalse(live.allocation(True,True,n)[2])
    def test_paused_and_overlapping(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);video=p/'source.wav';job=p/'check.json'
            with wave.open(str(video),'wb') as f:
                f.setparams((1,2,16000,0,'NONE','NONE'));f.writeframes(b'\x01\x10'*(16000*145))
            job.with_suffix('.pos').write_text('0 1 145 0')
            calls=[];texts=[];msgs=[];parallel=threading.Event()
            class Model:
                def transcribe(self,*a,**kw):
                    calls.append(threading.get_ident())
                    if len(calls)>=2:parallel.set()
                    return [Obj(words=[],start=x,end=x+.65,text=str(x)) for x in [5,7,9,11]],Obj(language='ja',duration_after_vad=10,language_probability=.94)
            class Translate:
                def translate(self,lines,lang,history,before,after,*a):
                    texts.append((lines,after,history))
                    assert parallel.wait(4)
                    return ['翻译'+x for x in lines]
            def sink(path,msg,**kw):msgs.append((msg,kw))
            with patch.object(live,'allocation',return_value=(2,4,True)),patch.object(live,'load_models',return_value=(Model(),Translate())),patch.object(live,'write_state',side_effect=sink):
                live.play(video,0,job,'auto',p,'turbo','zh')
            self.assertEqual(len(calls),8)
            self.assertFalse(threading.get_ident() in calls)
            self.assertIn('9',texts[0][1])
            self.assertEqual(len(texts[1][2]),2)
            partial=next(x[1] for x in msgs if '前两句' in x[0])
            self.assertEqual(partial['ranges'],[[0,9]])
            self.assertEqual(len(partial['rows']),2)
            self.assertEqual(msgs[-1][1]['ranges'],[[0,145]])
            self.assertTrue(msgs[-1][1]['done'])
            shutil.rmtree(p/'Subtitles'/'.cache')
            with patch.object(live,'load_models',side_effect=AssertionError("cache purge should not require inference")):
                live.play(video,0,job,'auto',p,'turbo','zh')
            self.assertEqual(json.loads(job.read_text())['rows'],msgs[-1][1]['rows'])
            self.assertFalse((p/'Subtitles'/'.cache').exists())
if __name__=='__main__':unittest.main()
