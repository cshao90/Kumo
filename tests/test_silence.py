import json,sys,tempfile,unittest,wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live

class Silence(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)
        self.video=self.base/'audio.wav'
        self.status=self.base/'check.json'

    def audio(self,seconds,signal=b'\0\0'):
        with wave.open(str(self.video),'wb') as f:
            f.setparams((1,2,16000,0,'NONE','NONE'))
            f.writeframes(signal*(16000*seconds))
        self.status.with_suffix('.pos').write_text(f'0 1 {seconds} 0 1')

    def run_job(self,model,translator,parallel,source='auto',target='zh'):
        with patch.object(live,'allocation',return_value=(2,2,parallel)), \
             patch.object(live,'low_memory',return_value=False), \
             patch.object(live,'load_models',return_value=(model,translator)):
            live.play(self.video,0,self.status,source,self.base,'asr',target)
        result=json.loads(self.status.read_text('utf-8'))
        self.assertTrue(result['done'])
        self.assertEqual(result['progress'],100)
        return result

    def test_silent_track_and_cached_language_switch(self):
        self.audio(40)
        model=Mock()
        translator=Mock()
        for target in ('zh','en','original'):
            result=self.run_job(model,translator,False,target=target)
            self.assertEqual(result['rows'],[])
            self.assertEqual(result['ranges'],[[0,40]])
            self.assertIn('未识别到对白',result['message'])
        model.transcribe.assert_not_called()
        translator.translate.assert_not_called()
        files=list(self.base.rglob('*.asr'))
        self.assertEqual(len(files),3)
        for path in files:self.assertIsNone(live.speech_record(path)[3])

    def test_vad_rejects_background_only(self):
        self.audio(12,b'\x00\x10')
        model=Mock()
        model.transcribe.return_value=([],Obj(duration_after_vad=0))
        translator=Mock()
        result=self.run_job(model,translator,True,source='ja')
        self.assertEqual(result['rows'],[])
        model.transcribe.assert_called_once()
        translator.translate.assert_not_called()

    def test_dialogue_after_silent_intro_and_prefetched_gap(self):
        self.audio(72)
        model=Mock()
        def read(media,track,n,total):
            import numpy as np
            return np.array([0. if n==0 else .5]),n*18,n*18,(n+1)*18
        speech=([Obj(words=[],start=1,end=3,text='こんにちは')],
                Obj(language='ja',duration_after_vad=2,language_probability=.99))
        model.transcribe.side_effect=[speech,([],Obj(duration_after_vad=0,language_probability=0)),speech]
        translator=Mock()
        translator.translate.return_value=['你好']
        with patch.object(live,'read_slot',side_effect=read):
            result=self.run_job(model,translator,True)
        self.assertEqual(result['ranges'],[[0,72]])
        self.assertEqual(result['rows'],[[19,21,'你好'],[55,57,'你好']])
        self.assertEqual(live.saved_rows(Path(result['file'])),result['rows'])
        self.assertEqual([c.args[1] for c in translator.translate.call_args_list],['ja','ja'])

if __name__=='__main__':unittest.main()
