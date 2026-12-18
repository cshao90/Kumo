"""Exercise the actual recognition paths with deterministic ASR and VAD stubs."""
import json,sys,tempfile,unittest,wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live

WATCH='ご視聴ありがとうございました。'
SUBSCRIBE='チャンネル登録お願いします。'
LOOP='来て、'*8

class AudioEvidence(unittest.TestCase):
    def recognize(self,mode,text,second='',voice=False):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            video=base/'test.wav'
            status=base/'status.json'
            status.with_suffix('.pos').write_text('0 1 4 0 0')
            with wave.open(str(video),'wb') as w:
                w.setparams((1,2,live.RATE,0,'NONE','NONE'))
                w.writeframes(b'\0\4'*4*live.RATE)
            def result(line):
                seg=Obj(text=line,words=[],start=1,end=3,no_speech_prob=.1,avg_logprob=-.1)
                return [seg],Obj(language='ja',duration_after_vad=2)
            model=Mock()
            model.transcribe.side_effect=[result(text),result(second)]
            spans=[(np.ones(2*live.RATE,'f'),1.,3.)]
            def frames(x):return np.full(len(x)//512,float(voice))
            with patch.object(live,'load_models',return_value=(model,None)), \
                 patch.object(live,'anime_windows',return_value=spans), \
                 patch.object(live,'speech_gaps',return_value=[]), \
                 patch('faster_whisper.vad.get_vad_model',return_value=frames):
                live.play(video,0,status,'ja',base,mode,'original','balanced','cpu')
            return json.loads(status.read_text('utf8'))['rows']

    def test_confirmation_needs_the_same_evidence(self):
        for mode in ('turbo','anime'):
            with self.subTest(mode=mode):
                self.assertEqual(self.recognize(mode,WATCH,SUBSCRIBE,True),[])
                self.assertEqual(self.recognize(mode,WATCH,'ご視聴ありがとうございます',True),[[1,3,WATCH]])
        self.assertFalse(live.same_outro(WATCH+SUBSCRIBE,WATCH))
        self.assertFalse(live.same_outro(WATCH,'これは「'+WATCH+'」という意味です'))
        self.assertTrue(live.same_outro(WATCH+SUBSCRIBE,SUBSCRIBE+WATCH))

    def test_failed_retry_never_restores_an_unvoiced_loop(self):
        for mode in ('turbo','anime'):
            with self.subTest(mode=mode):
                self.assertEqual(self.recognize(mode,LOOP),[])
                self.assertEqual(self.recognize(mode,LOOP,voice=True),[[1,3,'来て、来て、']])
                row,=self.recognize(mode,'早く'+LOOP+'待って。')
                self.assertTrue(row[2].startswith('早く') and row[2].endswith('待って。'))

    def test_empty_interval_cannot_borrow_neighbouring_speech(self):
        audio=np.zeros(3*live.RATE,'f')
        audio[:live.RATE]=.1
        rows=[[7,8,LOOP],[8,8.2,'はい'],[8.3,8.5,'うん'],[8.6,9,'はい、はい']]
        with patch('faster_whisper.vad.get_vad_model',side_effect=AssertionError):
            self.assertEqual(live.clean_rows(rows,'ja',audio,6),rows[1:])
        for text in ('ああああ','はい、はい、はい','1234'*8,'どうしたの？'+LOOP):
            self.assertFalse(live.pure_loop(text))
        self.assertTrue(live.pure_loop('あ'*7))

    def test_old_audio_generation_cannot_mask_missing_lines(self):
        with tempfile.TemporaryDirectory() as d:
            file=Path(d)/'0.asr'
            def read(rows,version='silero229'):
                file.write_text(json.dumps([rows,'','','ja',[0,4],version]))
                return live.speech_record(file,4)
            for rows in ([],[[0,1,'ありがとう。']],[[0,.2,'はい'],[.4,.6,'はい']]):
                self.assertIsNone(read(rows))
                self.assertEqual(read(rows,live.RECALL)[0],rows)
            for rows in ([[1,3,LOOP]],[[1,3,WATCH]],[[1,1.8,'ご視聴'],[1.9,3,'ありがとうございました。']]):
                self.assertIsNone(read(rows))
                self.assertEqual(read(rows,live.RECALL)[0],rows)

if __name__=='__main__':unittest.main()
