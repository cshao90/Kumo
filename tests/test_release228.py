from pathlib import Path
import sys,unittest,tempfile,json,hashlib,zipfile,zlib
from types import SimpleNamespace as Obj
from unittest.mock import patch
import numpy as np
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'pkg'),str(Path(__file__).resolve().parents[1])]
import live,download,contextual,model_pack

class Stream(unittest.TestCase):
    def test_short_replies_and_breath(self):
        for text in ('はい','うん','ううん','おやすみなさい','はぁ、もう行くよ。','いいえ','えっ？'):
            self.assertEqual(live.japanese_clean(text),text)
        self.assertEqual(live.japanese_clean('はぁ、はぁ'),'')
    def test_repetition(self):
        for text in ('行け','行け。','来て、'):
            self.assertEqual(live.japanese_clean(text*9),text*2)
        self.assertEqual(live.japanese_clean('10000000000円'),'10000000000円')
        rows=[[1,2,'はい'],[2,3,'はい'],[3,4,'はい']]
        self.assertEqual(live.clean_rows(rows,'ja',None,0),rows)
    def test_duration(self):
        line='ご視聴ありがとうございました'
        rows=[[8.25,8.47,line],[12,14,line]]
        self.assertEqual(live.clean_rows(rows,'ja',None,0),rows[1:])
        self.assertEqual(live.clean_rows(rows,'en',None,0),rows[1:])
    def test_particles(self):
        self.assertFalse(live.japanese_break('です','よね',.11))
        self.assertTrue(live.japanese_break('です','行く',.04))
        self.assertTrue(live.japanese_break('そうだよ','行く',.26))
        self.assertFalse(live.japanese_break('そうだね','行く',.33))
        self.assertTrue(live.japanese_break('そうだね','行く',.41))
        self.assertEqual(live.clean_rows([[0,1,'そうです'],[1.1,1.3,'ね']],'ja',None,0),[[0,1.3,'そうですね']])
        rows=[[0,1,'そう？'],[1.1,1.3,'ね']]
        self.assertEqual(live.clean_rows(rows,'ja',None,0),rows)
        seg=Obj(words=[Obj(start=0,end=.6,word='行きます'),Obj(start=.65,end=.9,word='か？'),Obj(start=.94,end=1.2,word='はい')])
        self.assertEqual(list(live.phrases([seg],0,0,2,lang='ja')),[[0,.9,'行きますか？'],[.94,1.2,'はい']])
    def test_silero(self):
        from faster_whisper.vad import VadOptions,get_speech_timestamps
        for cfg in (live.SILERO_MAIN,live.SILERO_RETRY):
            self.assertFalse(get_speech_timestamps(np.zeros(32000,np.float32),VadOptions(**cfg)))
        with patch('faster_whisper.vad.get_speech_timestamps',return_value=[dict(start=12800,end=14336)]) as vad:
            self.assertEqual(live.speech_gaps(np.ones(32000),7,7,9,[[7,7.55,'前'],[8.1,9,'後']]),[(10240,16896)])
            self.assertEqual(vad.call_args.args[1].speech_pad_ms,0)
            self.assertEqual(vad.call_args.args[1].threshold,.38)
            self.assertEqual(live.speech_gaps(np.ones(32000),7,7,9,[[7,8,'前']]),[])
    def test_update_store(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            m=root/'models'
            (m/'turbo').mkdir(parents=True)
            asr=m/'turbo/model.bin'
            asr.write_bytes(b'asr')
            (m/'qwen.gguf').write_bytes(b'old')
            (m/'turbo.ready').write_text('{"qwen.gguf":[]}')
            (root/download.MT_FILE).write_bytes(b'hy')
            files=[('turbo/model.bin','',hashlib.sha256(b'asr').hexdigest()),(download.MT_FILE,'',hashlib.sha256(b'hy').hexdigest())]
            with patch.object(download,'files',return_value=files),patch.dict(download.SIZES,{download.MT_FILE:2}),patch('urllib.request.urlopen',side_effect=AssertionError):
                download.check(m,'turbo',True)
                with self.assertRaises(FileNotFoundError):download.check(m,'turbo')
                download.install(root,'turbo',root/'status',root)
                download.check(m,'turbo')
                self.assertEqual((m/'qwen.gguf').read_bytes(),b'old')
                self.assertIn(download.MT_FILE,json.loads((m/'turbo.ready').read_text()))
    def test_prompt(self):
        req=contextual.hy_request('翻译',{'前文':'あ','待译':{'1':'え'}},['1'])
        self.assertEqual([x['role'] for x in req['messages']],['user'])
        self.assertTrue(req['messages'][0]['content'].endswith('{"1":"え"}'))
    @unittest.skipIf(sys.platform=='win32','Sparse test fixture requires POSIX')
    def test_zip64(self):
        with tempfile.TemporaryDirectory() as d:
            big=Path(d)/'model';small=Path(d)/'notice'
            size=download.SIZES[download.MT_FILE]
            with big.open('wb') as f:f.truncate(size)
            small.write_bytes(b'ok')
            pack=model_pack.Pack([(str(big),size,0),(str(small),2,zlib.crc32(b'ok'))])
            with zipfile.ZipFile(pack) as z:
                a,b=z.infolist()
                self.assertEqual(a.file_size,size)
                with z.open(a) as f:self.assertEqual(f.read(4),bytes(4))
                self.assertEqual(z.read(b),b'ok')

class Runtime(unittest.TestCase):
    def test_cuda_start_verbosity_and_device(self):
        from unittest.mock import Mock,MagicMock
        import io,subprocess
        t=contextual.Translator(Path('.'),2)
        t.cuda=(Path('engine/llama-server.exe'),Path('runtime'))
        t.http=MagicMock()
        t.http.open.return_value.__enter__.return_value.status=200
        process=Mock()
        process.stdout=io.BytesIO(b'I load_tensors: offloaded 33/33 layers to GPU\nI srv load_model: model loaded\n')
        process.poll.return_value=None
        with patch('contextual.socket.socket') as sock,patch('contextual.subprocess.Popen',return_value=process) as popen:
            sock.return_value.__enter__.return_value.getsockname.return_value=('127.0.0.1',12345)
            t.start()
            args=popen.call_args.args[0]
            self.assertEqual(args[args.index('--verbosity')+1],'4')
            self.assertEqual(popen.call_args.kwargs['stderr'],subprocess.STDOUT)
            self.assertTrue(t.cuda_active)
            self.assertEqual(popen.call_count,1)
            t.close()
    def test_gpu_diagnostics(self):
        r=contextual.CudaReport()
        r.feed(b'llama: offloaded 0/33 layers to GPU')
        with self.assertRaisesRegex(contextual.CudaStartup,'未分配'):r.check()
        r.feed(b'load_tensors: offloaded  12/33 layers to GPU')
        r.feed(b'srv: model loaded')
        r.feed(b'offloaded 32/33 layers to GPU')
        self.assertEqual(r.check(),(12,33))
        r=contextual.CudaReport()
        r.feed(b'CUDA error: out of memory')
        self.assertEqual(r.reason,'显存分配失败')
    def test_partial_gpu_before_cpu(self):
        from unittest.mock import Mock
        t=contextual.Translator(Path('.'),2)
        t.performance=Mock()
        t.cuda=('exe','runtime')
        t.launch=Mock(side_effect=[contextual.CudaStartup('显存分配失败'),(12,33)])
        t.start()
        t.launch.assert_called_with(t.cuda,limited=True)
        self.assertTrue(t.cuda_active)
        t.performance.set_translation_device.assert_called_with('GPU 翻译 12/33 层',False)
    def test_request_rejection_does_not_retire_gpu(self):
        from urllib.error import HTTPError
        from unittest.mock import Mock
        t=contextual.Translator(Path('.'),2)
        t.start=Mock()
        t.cuda_active=True
        t.url='http://127.0.0.1:1'
        t.key='test'
        t.http=Mock()
        t.http.open.side_effect=HTTPError(t.url,400,'bad request',{},None)
        with self.assertRaises(contextual.CutOff):t.ask('test',{'待译':{'1':'test'}},['1'])
        self.assertTrue(t.cuda_active)
    def test_context_question_never_adds_a_subtitle(self):
        from unittest.mock import Mock
        t=object.__new__(contextual.Translator)
        m={'原文语言':'日语','目标语言':'简体中文','上文原句':['会計はどうする？'],'待译':{'1':'私が持ちます。','2':'ありがとう。'}}
        t.request=Mock(return_value={'1':'怎么付账？','2':'我来付。','3':'谢谢。'})
        self.assertEqual(t.ask('test',m,['1','2']),{'1':'我来付。','2':'谢谢。'})
        self.assertEqual(t.request.call_args.args[1]['待译']['1'],'会計はどうする？')
        self.assertEqual(m['上文原句'],['会計はどうする？'])
        t.request.side_effect=contextual.CutOff({'1':'怎么付账？','2':'我来付。'})
        with self.assertRaises(contextual.CutOff) as caught:t.ask('test',m,['1','2'])
        self.assertEqual(caught.exception.complete,{'1':'我来付。'})
