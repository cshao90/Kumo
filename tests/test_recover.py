import sys,unittest,json,tempfile,hashlib,wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as mt,live,download
class Recovery(unittest.TestCase):
    def setUp(self):
        self.translator=object.__new__(mt.Translator)
        self.translator.cancel=lambda:False
    def test_truncated_review(self):
        asked=[]
        def ask(prompt,material,keys):
            asked.append(keys)
            if len(asked)==1:return mt.parse_reply('{"1":"走吧","2":"他还没',keys)
            if len(asked)==2:return mt.parse_reply('{"2":"他还没到","3":"等等',keys)
            return mt.parse_reply('{"3":"等等他。"}',keys)
        self.translator.ask=ask
        got=self.translator.translate(['行こう','まだ来てない','待って'],'ja',[],'','')
        self.assertEqual(got,['走吧','他还没到','等等他。'])
        self.assertEqual(asked,[['1','2','3'],['2','3'],['3']])
    def test_column44(self):
        def ask(prompt,material,keys):
            if keys==['1']:return {'1':'你好'}
            if keys==['3']:return {'3':'再见'}
            json.loads(' '*43+'"broken')
        self.translator.ask=ask
        got=self.translator.translate(['hello','sorry','goodbye'],'en',[],'','')
        self.assertEqual(got,['你好',mt.RAW+'sorry','再见'])
    def test_jump(self):
        self.translator.ask=lambda *a:(_ for _ in ()).throw(mt.Jumped())
        self.assertRaises(mt.Jumped,self.translator.translate,['hello'],'en',[],'','')
    def test_invalid_marker(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d);marker=f/'asr.ready'
            marker.write_text('{"model":"cut')
            (f/'model').write_bytes(b'model')
            with patch.object(download,'files',return_value=[('model','url',hashlib.sha256(b'model').hexdigest())]):
                download.check(f,'asr')
                self.assertIn('model',json.loads(marker.read_text()))
                marker.write_text('{"model":"cut')
                (f/'model').write_bytes(b'changed')
                self.assertRaises(ValueError,download.check,f,'asr')
    def test_broken_asr(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);f=p/'video.wav';job=p/'job.json'
            with wave.open(str(f),'wb') as w:
                w.setparams((1,2,16000,0,'NONE','NONE'));w.writeframes(b'\x01\x10'*48000)
            st=f.stat()
            tag=f'{f.resolve()}|{st.st_size}|{st.st_mtime_ns}|0|auto|turbo|{live.JP_TIMING_REVISION}'
            part=p/'Subtitles'/'.cache'/('speech-'+hashlib.sha256(tag.encode()).hexdigest()[:16])/'0.asr'
            part.parent.mkdir(parents=True)
            part.write_text('[[[0.0,2.2,"unterminated')
            class Model:
                def transcribe(self,*a,**kw):
                    return [Obj(words=[],start=0,end=2,text='hi')],Obj(language='en',duration_after_vad=2,language_probability=1)
            with patch.object(live,'load_models',return_value=(Model(),self.translator)):
                live.play(f,0,job,'auto',p,'turbo','original')
            self.assertEqual(live.speech_record(part)[0][0][2],'hi')
            self.assertTrue(json.loads(job.read_text())['done'])
if __name__=='__main__':unittest.main()
