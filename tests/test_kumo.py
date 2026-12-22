import sys,tempfile,hashlib,json,unittest,io,shutil,os,math
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as Obj
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live,download,contextual
import av,numpy as np

class Reply(io.BytesIO):
    def __init__(self,content,status=200,offset=0,total=0):
        super().__init__(content)
        self.status=status
        self.headers={'Content-Range':f'bytes {offset}-{offset+len(content)-1}/{total}','Content-Length':str(len(content))}

class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.base=Path(self.tmp.name)
        self.dest=self.base/'model.bin'
        self.expected=b"abcd0123456789"
    def tearDown(self):self.tmp.cleanup()
    def fetch(self,opener):
        download.fetch(self.dest,'https://example.invalid/model',hashlib.sha256(self.expected).hexdigest(),
            len(self.expected),lambda *a:None,opener=opener,sleep=lambda *a:None)
        self.assertEqual(self.dest.read_bytes(),self.expected)

    def test_resume_on_connection_loss(self):
        data=self.expected
        self.dest.with_name('model.bin.part').write_bytes(data[:3])
        requests=[]
        def opener(req,timeout):
            requests.append(req.get_header('Range'))
            start,end=map(int,requests[-1].split('=')[1].split('-'))
            if len(requests)==2:raise OSError("dropped")
            return Reply(data[start:end+1],206,start,len(data))
        with patch.object(download,'CHUNK',5):self.fetch(opener)
        self.assertEqual(requests,['bytes=3-7','bytes=8-12','bytes=8-12','bytes=13-13'])
    def test_incomplete_http_200_does_not_loop(self):
        for declared in (True,False):
            partial=self.dest.with_name('model.bin.part')
            partial.write_bytes(self.expected[:3])
            calls=[]
            def opener(req,timeout):
                calls.append(1)
                if len(calls)>8:self.fail('Unbounded retry')
                response=Reply(b'ERROR')
                if not declared:response.headers.clear()
                return response
            with self.assertRaises(OSError):self.fetch(opener)
            self.assertEqual(len(calls),8)
            self.assertFalse(self.dest.exists())
            if declared:self.assertEqual(partial.read_bytes(),self.expected[:3])
    def test_unsatisfiable_loop_is_bounded(self):
        from urllib.error import HTTPError
        calls=[]
        def opener(req,timeout):
            calls.append(1)
            if len(calls)>16:self.fail('Unbounded retries after 416')
            if req.get_header('Range').startswith('bytes=0-'):
                return Reply(self.expected[:3],206,0,len(self.expected))
            raise HTTPError(req.full_url,416,'Invalid range',{},None)
        with self.assertRaises(OSError):self.fetch(opener)
        self.assertEqual(len(calls),16)
    def test_server_ignores_range(self):
        self.dest.with_name('model.bin.part').write_bytes(b'xyz')
        self.fetch(lambda *a,**k:Reply(self.expected))
    def test_valid_local_file_offline(self):
        self.dest.write_bytes(self.expected)
        self.fetch(lambda *a,**k:self.fail('unexpected download'))
    def test_reject_corrupt(self):
        with self.assertRaises(ValueError):self.fetch(lambda *a,**k:Reply(b'x'*len(self.expected)))
        self.assertFalse(self.dest.exists())
    def test_wrong_content_range(self):
        with self.assertRaises(OSError):self.fetch(lambda *a,**k:Reply(self.expected,206,5,len(self.expected)))
    def test_schedule(self):
        self.assertEqual(list(live.schedule(360.2,30,False)),list(range(20,26)))
        self.assertEqual(list(live.schedule(359,22,True)),[19,20,21]+list(range(19)))
    def test_words(self):
        words=[Obj(word=str(i),start=i,end=i+.35) for i in [17,18,19]]
        seg=[Obj(words=words)]
        got=list(live.phrases(seg,0,0,18))+list(live.phrases(seg,0,18,36))
        self.assertEqual(''.join(x[2] for x in got),'171819')
        self.assertLessEqual(got[0][1],got[1][0])
    def test_short_clauses(self):
        spans=[('教室、',2.56,3.44),('廊下の窓を開け、',3.68,5.22),('新しい空気を入れましょう。',5.54,7.54)]
        seg=Obj(words=[Obj(word=x,start=a,end=b) for x,a,b in spans])
        self.assertEqual([x[2] for x in live.phrases([seg],0,0,18)],['教室、廊下の窓を開け、','新しい空気を入れましょう。'])
    def test_subtitle_timing(self):
        self.assertIn('00:00:02,930 --> 00:00:05,110',live.srt([[2.93,5.11,'hello','你好']],3))
    def test_context(self):
        t=object.__new__(contextual.Translator)
        calls=[]
        def ask(prompt,m,keys):
            calls.append(m)
            return {'场景':'用餐','1':'我请客。'}
        t.ask=ask
        out=t.translate(["It's on me."],'en',[[1,2,'Jill','吉尔']],'before','The waiter comes.','Jill=吉尔')
        self.assertEqual(out,['我请客。'])
        self.assertIn('The waiter comes.',str(calls[0]))
        self.assertIn('吉尔',str(calls[0]))
        self.assertEqual(calls[0]['待译'],{'1':"It's on me."})
    def test_bounds(self):
        import wave
        fn=self.base/'音轨.wav'
        with wave.open(str(fn),'wb') as f:
            f.setparams((1,2,16000,0,'NONE','NONE'))
            f.writeframes(np.random.default_rng(22).integers(-500,500,size=16000*58,dtype=np.int16).tobytes())
        with av.open(str(fn)) as media:
            a=[live.read_slot(media,0,i,58) for i in range(4)]
            self.assertEqual([x[3] for x in a[:-1]],[x[2] for x in a[1:]])
            self.assertEqual(a[-1][3],58)
            self.assertEqual(len(a[0][0]),25*16000)
            self.assertEqual(live.read_slot(media,0,0,58)[3],a[0][3])
    def test_whole_and_replay(self):
        import wave
        fn=self.base/'有 空格.wav'
        with wave.open(str(fn),'wb') as f:
            f.setparams((1,2,16000,0,'NONE','NONE'))
            f.writeframes(np.ones(16000*55,dtype=np.int16).__mul__(500).tobytes())
        clock=self.base/'state.pos';status=self.base/'state.json'
        clock.write_text('37 1 55 1')
        requests=[]
        class Asr:
            def transcribe(self,audio,**kw):
                return [Obj(words=[],start=5,end=6,text='hai')],Obj(language='ja',duration_after_vad=1,language_probability=.99)
        class Tr:
            def translate(self,lines,*a):requests.append(lines);return ['好']*len(lines)
        with patch.object(live,'load_models',return_value=(Asr(),Tr())):
            live.play(fn,0,status,'auto',self.base,'turbo')
        self.assertEqual(len(requests),3)
        parsed=json.loads(status.read_text())
        self.assertTrue(parsed['done']);self.assertEqual(parsed['ranges'],[[0,55]])
        self.assertEqual(len(parsed['rows']),3)
        self.assertTrue(Path(parsed['file']).exists())
        clock.write_text('0 0 55 2')
        with patch.object(live,'load_models',side_effect=RuntimeError("cache miss")):
            live.play(fn,0,status,'auto',self.base,'turbo')
        replay=json.loads(status.read_text())
        self.assertTrue(replay['done'])
        self.assertEqual(parsed['rows'],replay['rows'])
        self.assertEqual(parsed['ranges'],replay['ranges'])
        self.assertEqual(parsed['file'],replay['file'])
        self.assertIn('本地字幕',replay['message'])
        with patch.object(live,'load_models',side_effect=AssertionError("ASR repeated")),patch.object(live,'read_slot',side_effect=AssertionError("decode repeated")):
            for code in ['original','ja']:
                live.play(fn,0,status,'auto',self.base,'turbo',code)
                changed=json.loads(status.read_text())
                self.assertTrue(changed['file'].endswith('.'+code+'.srt'))
                self.assertEqual([r[:2] for r in parsed['rows']],[r[:2] for r in changed['rows']])
                self.assertEqual([r[2] for r in changed['rows']],['hai']*3)
        self.assertTrue(Path(parsed['file']).exists())
    def test_language(self):
        t=contextual.Translator(self.base,1)
        self.assertEqual(t.translate(['繁體字'],'zh',[],'','',target='zh'),['繁体字'])
        self.assertEqual(t.translate(['开门'],'zh',[],'','',target='zh-Hant'),['開門'])
        self.assertEqual(contextual.target_name('custom-Icelandic'),'Icelandic')
        self.assertRaises(ValueError,contextual.target_name,'custom-../test')
        self.assertEqual(len(contextual.TARGETS),52)
        calls=[]
        def reply(prompt,material,keys):
            calls.append(prompt)
            return {'场景':'用餐','1':'今晚我请客。'} if len(calls)==1 else {'1':'今夜は私のおごりです。'}
        t.ask=reply
        self.assertEqual(t.translate(['今晚我请客。'],'zh',[],'','',target='ja'),['今夜は私のおごりです。'])
        self.assertEqual(len(calls),2)

if __name__=='__main__':unittest.main()
