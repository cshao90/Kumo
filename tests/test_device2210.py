"""Device startup checks with a stub server, no CUDA driver or network."""
import io
import json
import tempfile
from types import SimpleNamespace
import wave
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock,Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual
import download
import live


class LaunchTests(unittest.TestCase):
    def test_pool_size_and_child_cuda_isolation(self):
        base=Path.cwd()/'Kumo Data'
        asr=download.gpu_directory(base)
        mt=download.translation_directory(base)
        bundled=mt/'runtime'
        other=str(base/'tools')
        inherited=os.pathsep.join([str(asr),other,'"'+str(bundled)+'"',str(asr)+os.sep])
        for fast,available,expected in [(False,16,6),(True,16,16),(True,24,24)]:
            for selected in (None,asr,bundled):
                with self.subTest(fast=fast,cores=available,runtime=selected):
                    threads=live.allocation(fast,False,available)[1]
                    t=contextual.Translator(base/'models',threads)
                    t.performance=Mock(cpus=list(range(available)),shared_vram=False)
                    self.addCleanup(t.close)
                    t.http=MagicMock()
                    t.http.open.return_value.__enter__.return_value.status=200
                    process=Mock()
                    process.poll.return_value=None
                    process.stdout=io.BytesIO(b'load_tensors: offloaded 33/33 layers to GPU\n')
                    cuda=(mt/'engine'/'llama-server.exe',selected) if selected else None
                    with patch.dict(os.environ,{'PATH':inherited}), \
                         patch('contextual.socket.socket') as sock, \
                         patch('contextual.subprocess.Popen',return_value=process) as popen:
                        sock.return_value.__enter__.return_value.getsockname.return_value=('127.0.0.1',12345)
                        t.launch(cuda)
                        args=popen.call_args.args[0]
                        self.assertEqual(args[args.index('-t')+1],str(expected))
                        self.assertEqual(args[args.index('-tb')+1],str(expected))
                        paths=popen.call_args.kwargs['env']['PATH'].split(os.pathsep)
                        self.assertEqual(paths,([str(selected)] if selected else [])+[other])
                        self.assertEqual(os.environ['PATH'],inherited)
                        t.close()

    def test_probe_keeps_user_paths(self):
        with patch.dict(os.environ,{'PATH':os.pathsep.join(['tools','cuda','app'])}):
            env=download.translation_environment(Path('cuda'))
            self.assertEqual(env['PATH'].split(os.pathsep),['cuda','tools','app'])
            self.assertEqual(os.environ['PATH'].split(os.pathsep),['tools','cuda','app'])


class DeviceRoutingTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.status=self.base/'job.json'
        self.clock=self.status.with_suffix('.pos')
        self.clock.write_text('0 1 4 0 1')
        self.clip=self.base/'clip.wav'
        with wave.open(str(self.clip),'wb') as stream:
            stream.setparams((1,2,16000,0,'NONE','NONE'))
            stream.writeframes(b'\x00\x04'*64000)

        # Exercise the real component selection, including the shared runtime.
        speech=download.gpu_directory(self.base)
        mt=download.translation_directory(self.base)
        speech.mkdir(parents=True)
        (mt/'engine').mkdir(parents=True)
        for name in download.GPU_REQUIRED:(speech/name).touch()
        (speech/'ready').touch()
        for name in download.LLAMA_ENGINE_FILES:(mt/'engine'/name).touch()
        (mt/'ready').write_text('shared')

    def route(self,device,oom=False):
        cpu=Mock()
        gpu=Mock()
        segment=SimpleNamespace(start=.5,end=1.5,text='駅はどこですか？',words=[])
        info=SimpleNamespace(language='ja',duration_after_vad=1)
        cpu.transcribe.return_value=gpu.transcribe.return_value=([segment],info)
        if oom:gpu.transcribe.side_effect=RuntimeError('CUDA out of memory')
        loaded=[]
        def load(folder,mode,threads,device='cpu',compute='int8'):
            loaded.append((device,threads))
            return gpu if device=='cuda' else cpu

        def answer(translator,*args):
            translator.start()
            self.assertTrue(translator.cuda_active)
            return {'1':'车站在哪儿？'}

        process=Mock()
        process.poll.return_value=None
        process.stdout=io.BytesIO(b'load_tensors: offloaded 12/33 layers to GPU\n')
        http=MagicMock()
        http.open.return_value.__enter__.return_value.status=200
        with (patch.object(live.sys,'platform','win32'),
              patch.object(live.Performance,'allowed',return_value=list(range(16))),
              patch.object(live.Performance,'bind'),
              patch.object(live,'check'),
              patch.object(live,'low_memory',return_value=False),
              patch.object(live,'vram_available',return_value=8*1024**3) as vram,
              patch.object(live,'cuda_runtime',return_value=(Mock(),'int8_float16')) as runtime,
              patch.object(live,'load_speech',side_effect=load),
              patch.object(live,'speech_gaps',return_value=[]),
              patch.object(contextual.Translator,'ask_once',answer),
              patch('contextual.urllib.request.build_opener',return_value=http),
              patch('contextual.socket.socket') as sock,
              patch('contextual.subprocess.Popen',return_value=process) as popen):
            sock.return_value.__enter__.return_value.getsockname.return_value=('127.0.0.1',12345)
            live.play(self.clip,0,self.status,'ja',self.base,'turbo','zh','fast',device)
            self.assertEqual(json.loads(self.status.read_text())['rows'],[[.5,1.5,'车站在哪儿？']])
            perf=json.loads(self.status.with_suffix('.perf').read_text())
            self.assertIn('GPU 翻译 12/33 层',perf['mode'])
            self.assertEqual((perf['asr_done'],perf['asr_total']),(1,1))
            popen.assert_called_once()
            args=popen.call_args.args[0]
            self.assertEqual(args[args.index('--device')+1],'CUDA0')
            if device=='gpu-mt':
                runtime.assert_not_called()
                vram.assert_not_called()
            else:
                runtime.assert_called_once()
                vram.assert_called_once()
            if oom:
                gpu.model.unload_model.assert_called_once()
                self.assertFalse(self.status.with_suffix('.gpu').exists())
            return loaded,args,perf['mode']

    def test_auto_recognizes_on_8gb_and_reserves_vram_for_both(self):
        loaded,args,mode=self.route('auto')
        self.assertEqual(loaded,[('cuda',2)])
        self.assertIn('GPU 识别',mode)
        self.assertEqual(args[args.index('--fit-target')+1],'1792')
        self.assertEqual(args[args.index('-ub')+1],'128')

    def test_gpu_mt_never_invokes_installed_gpu_asr(self):
        loaded,args,mode=self.route('gpu-mt')
        self.assertEqual(loaded,[('cpu',16)])
        self.assertIn('CPU 识别',mode)
        self.assertEqual(args[args.index('--fit-target')+1],'1280')

    def test_asr_oom_keeps_gpu_translation(self):
        loaded,args,mode=self.route('auto',oom=True)
        self.assertEqual(loaded,[('cuda',2),('cpu',16)])
        self.assertIn('CPU 识别（GPU 回退）',mode)
        self.assertEqual(args[args.index('--fit-target')+1],'1280')

    def test_16_thread_affinity_rebalances_when_stage_finishes(self):
        cpus=list(range(16))
        with patch.object(live.Performance,'allowed',return_value=cpus):
            self.assertEqual(live.allocation(True,False),(16,16,True))
            perf=live.Performance(self.clock,self.status.with_suffix('.perf'),True)
        perf.child=Mock(pid=9999)
        perf.child.poll.return_value=None
        assigned={}
        perf.bind=lambda pid,mask:assigned.update({pid:mask})
        with perf.stage('translation',1):
            self.assertEqual(assigned[perf.child.pid],cpus)
            with perf.stage('speech',1):
                self.assertEqual(assigned[os.getpid()],cpus[:12])
                self.assertEqual(assigned[perf.child.pid],cpus[12:])
                self.clock.write_text('0 1 4 0 0')
                perf.tick()
                self.assertEqual(assigned[os.getpid()],cpus[:7])
                self.assertEqual(assigned[perf.child.pid],cpus[7:14])
                perf.set_translation_device('GPU 翻译 33/33 层',True)
                for paused,budget in ((0,14),(1,16)):
                    self.clock.write_text(f'0 1 4 0 {paused}')
                    perf.tick()
                    self.assertEqual(assigned[os.getpid()],cpus[:budget])
                    self.assertEqual(assigned[perf.child.pid],cpus[budget-2:budget])
                    data=json.loads(perf.path.read_text('utf-8'))
                    self.assertEqual((data['asr_cpus'],data['mt_cpus']),(budget,2))
                self.clock.write_text('0 1 4 0 0')
                perf.set_translation_device('GPU 翻译 12/33 层')
                self.assertEqual(assigned[os.getpid()],cpus[:7])
                self.assertEqual(assigned[perf.child.pid],cpus[7:14])
                perf.gpu=True
                perf.tick()
                self.assertEqual(assigned[os.getpid()],cpus[:2])
                self.assertEqual(assigned[perf.child.pid],cpus[2:14])
                self.clock.write_text('0 1 4 0 1')
                perf.tick()
                self.assertEqual(assigned[os.getpid()],cpus[:4])
                self.assertEqual(assigned[perf.child.pid],cpus[4:])
                self.clock.write_text('0 1 4 0 0')
            self.assertEqual(assigned[perf.child.pid],cpus[:14])
            self.clock.write_text('0 1 4 0 1')
            perf.tick()
            self.assertEqual(assigned[perf.child.pid],cpus)


if __name__=='__main__':
    unittest.main()
