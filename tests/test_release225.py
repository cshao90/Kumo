import hashlib, json, shutil, sys, tempfile, unittest, wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
from zipfile import ZipFile
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual, download, live

class Release225(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)
        self.video=self.base/'voice.wav'
        self.status=self.base/'job.json'
        with wave.open(str(self.video),'wb') as out:
            out.setparams((1,2,16000,0,'NONE','NONE'))
            out.writeframes(b'\x7f\x00'*(16000*10))
        self.status.with_suffix('.pos').write_text('0 1 10 0 1')
    def test_greetings_keep_order_and_ignore_incorrect_prior_translation(self):
        translator=object.__new__(contextual.Translator)
        translator.ask=Mock(side_effect=lambda *args:{'场景':'睡前','1':'关灯。'})
        prior=[[1,2,'もう遅い。','请慢用']]
        for target,meal in [('zh','请慢用。'),('zh-Hant','請慢用。')]:
            got=translator.translate(['おやすみなさい。','電気を消して。','召し上がれ。'],
                                     'ja',prior,'','夕食を食べよう。',target=target)
            self.assertEqual(got,['晚安。','关灯。',meal])
            material=translator.ask.call_args.args[1]
            self.assertEqual(material['上文原句'],['もう遅い。'])
            self.assertNotIn('请慢用',str(material))
            self.assertEqual(len(material['待译']),1)
        self.assertIsNone(contextual.japanese_greeting('おやすみですか？','zh'))

    def test_adaptive_gain_and_recover_missed_dialogue(self):
        info=Obj(language='ja',duration_after_vad=2,language_probability=.99)
        weak=Obj(words=[],start=.3,end=.55,text='うん',no_speech_prob=.1,avg_logprob=-.3)
        noise=Obj(words=[],start=.6,end=.9,text='unknown',no_speech_prob=.8,avg_logprob=-1.3)
        model=Mock()
        model.transcribe.side_effect=[([],info),([weak,noise],info)]
        translator=Mock()
        translator.translate.return_value=['嗯']
        with patch.object(live,'load_models',return_value=(model,translator)), \
             patch.object(live,'speech_gaps',return_value=[(4*16000,5*16000)]):
            live.play(self.video,0,self.status,'auto',self.base,'asr','zh')
        result=json.loads(self.status.read_text())
        self.assertEqual(result['rows'],[[4.3,4.55,'嗯']])
        self.assertFalse(model.transcribe.call_args.kwargs['vad_filter'])
        self.assertEqual(model.transcribe.call_args.kwargs['language'],'ja')
        self.assertGreater(float(abs(live.lift_quiet_audio(np.array([.003]))).max()),.003)

    def test_cuda_lazy_decode_failure_resumes_same_chunk_on_cpu(self):
        gpu,cpu=Mock(),Mock()
        info=Obj(language='ja',duration_after_vad=1,language_probability=.98)
        def delayed_error():
            yield Obj(words=[],start=1,end=2,text='discard')
            raise RuntimeError('CUDA out of memory')
        gpu.transcribe.return_value=delayed_error(),info
        cpu.transcribe.return_value=[Obj(words=[],start=3,end=4,text='おやすみ')],info
        translator=Mock()
        translator.translate.return_value=['晚安。']
        with patch.object(live,'should_use_cuda',return_value=True),patch.object(live,'check'), \
             patch.object(live,'cuda_runtime',return_value=(Mock(),'int8_float16')), \
             patch.object(live,'load_speech',side_effect=[gpu,cpu]) as load, \
             patch.object(live,'Translator',return_value=translator),patch.object(live,'speech_gaps',return_value=[]):
            live.play(self.video,0,self.status,'ja',self.base,'asr','zh')
        self.assertEqual(load.call_count,2)
        self.assertEqual(load.call_args_list[0].args[-2:],('cuda','int8_float16'))
        self.assertEqual(json.loads(self.status.read_text())['rows'],[[3,4,'晚安。']])
        self.assertFalse(self.status.with_suffix('.gpu').exists())

    def test_gpu_audio_cpu_budget_follows_playback(self):
        for paused,budget,audio in [(False,14,2),(True,16,4)]:
            speech,mt=live.Performance.plan(list(range(16)),paused,True,True,True,gpu=True)
            self.assertEqual((len(speech),len(mt)),(audio,budget-audio))
            self.assertFalse(set(speech)&set(mt))

    def test_optional_cuda_archive_installs_only_runtime_files(self):
        archive=self.base/'runtime.zip'
        with ZipFile(archive,'w') as bundle:
            bundle.writestr('release/bin/nvrtc-builtins64_128.dll',b'test')
            bundle.writestr('release/bin/nvrtc64_120_0.alt.dll',b'unused')
            bundle.writestr('release/LICENSE.txt','license')
            bundle.writestr('release/include/header.h','header')
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        size=archive.stat().st_size
        packages=[('cuda_nvrtc','nvrtc','https://example.invalid/runtime.zip',digest,size)]
        with patch.object(download.sys,'platform','win32'),patch.object(download,'GPU_COMPONENTS',packages), \
             patch.object(download,'GPU_REQUIRED',('nvrtc-builtins64_128.dll',)), \
             patch.object(download,'fetch',side_effect=lambda path,*_:shutil.copyfile(archive,path)) as fetch:
            download.install_gpu(self.base,self.status)
            download.install_gpu(self.base,self.status)
            self.assertTrue(download.gpu_ready(self.base))
        fetch.assert_called_once()
        files={p.name for p in download.gpu_directory(self.base).iterdir()}
        self.assertEqual(files,{'cuda_nvrtc.json','cuda_nvrtc-LICENSE.txt','nvrtc-builtins64_128.dll','ready'})

if __name__=='__main__':unittest.main()
