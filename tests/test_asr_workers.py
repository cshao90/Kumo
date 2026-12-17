import json,sys,tempfile,threading,unittest,wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live

class WorkerSelection(unittest.TestCase):
    def test_worker_count(self):
        self.assertEqual(live.speech_workers(True,False,16,8),2)
        self.assertEqual(live.speech_workers(True,True,16,8),1)
        self.assertEqual(live.speech_workers(False,False,16,8),1)
        self.assertEqual(live.speech_workers(True,False,16,1),1)
        self.assertEqual(live.speech_workers(True,False,16,8,True,8*1024**3),2)
        self.assertEqual(live.speech_workers(True,False,16,8,True,2*1024**3),1)

    def test_native_pools_share_total_threads_and_retry_with_one(self):
        for budget in (8,16,20,24):
            with patch('faster_whisper.WhisperModel',side_effect=[MemoryError(),Mock()]) as load:
                live.load_speech(Path('test'),'turbo',budget,workers=2)
                self.assertEqual([(c.kwargs['num_workers'],c.kwargs['cpu_threads']) for c in load.call_args_list],
                                  [(2,budget//2),(1,budget)])

    def route(self,fail):
        barrier=threading.Barrier(2,timeout=4)
        dual,single,cpu=Mock(),Mock(),Mock()
        dual.model.num_workers=2
        single.model.num_workers=1
        cpu.model.num_workers=1
        ongoing=set()
        def decode(audio,**kwargs):
            rows=[Obj(words=[],start=6,end=7,text='台詞')]
            return rows,Obj(duration_after_vad=1,language='ja')
        def bad(audio,**kwargs):
            def segments():
                thread=threading.get_ident()
                ongoing.add(thread)
                try:
                    barrier.wait()
                    yield Obj(words=[],start=6,end=7,text='discard')
                    raise RuntimeError('CUDA out of memory')
                finally:ongoing.remove(thread)
            return segments(),Obj(language='ja',duration_after_vad=1)
        def drain():
            self.assertFalse(ongoing,'a previous generator still owns the CUDA model')
        dual.model.unload_model.side_effect=drain
        dual.transcribe.side_effect=bad
        single.transcribe.side_effect=RuntimeError('CUDA out of memory') if fail=='twice' else decode
        cpu.transcribe.side_effect=decode
        tr=Mock()
        tr.translate.side_effect=lambda lines,*args:lines
        order=[MemoryError(),cpu] if fail=='startup' else [dual,single,cpu]
        with (tempfile.TemporaryDirectory() as tmp,patch.object(live,'low_memory',return_value=False),
              patch.object(live.Performance,'allowed',return_value=list(range(16))),
              patch.object(live.Performance,'bind'),patch.object(live,'should_use_cuda',return_value=True),
              patch.object(live,'vram_available',return_value=7*1024**3),
              patch.object(live,'cuda_runtime',return_value=(Mock(),'int8_float16')),
              patch.object(live,'Translator',return_value=tr),patch.object(live,'check'),
              patch.object(live,'load_speech',side_effect=order) as load,patch.object(live,'speech_gaps',return_value=[])):
            base=Path(tmp)
            video=base/'movie.wav'
            status=base/'job.json'
            status.with_suffix('.pos').write_text('0 1 54 0 1')
            with wave.open(str(video),'wb') as f:
                f.setparams((1,2,16000,0,'NONE','NONE'))
                f.writeframes(b'\x00\x04'*16000*54)
            live.play(video,0,status,'ja',base,'turbo','zh','fast','auto')
            stats=json.loads(status.with_suffix('.perf').read_text())
            self.assertEqual(load.call_args_list[0].kwargs['workers'],2)
            self.assertEqual(stats['asr_done'],3)
            self.assertEqual(stats['asr_workers'],1)
            self.assertEqual([v[2] for v in json.loads(status.read_text())['rows']],['台詞']*3)
            if fail!='startup':
                dual.model.unload_model.assert_called_once()
                self.assertIn('cuda',load.call_args_list[1].args)
            if fail=='once':
                self.assertIn('GPU 识别',stats['mode'])
                self.assertEqual(load.call_count,2)
                cpu.transcribe.assert_not_called()
            else:
                self.assertIn('CPU 识别',stats['mode'])
                self.assertNotIn('改为单片段识别',stats['gpu_note'])
                self.assertFalse(status.with_suffix('.gpu').exists())

    def test_simultaneous_oom_resumes_on_gpu(self):self.route('once')
    def test_second_oom_retries_on_cpu(self):self.route('twice')
    def test_initial_gpu_memory_error(self):self.route('startup')
