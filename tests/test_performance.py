import sys,tempfile,json,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
from common import Performance
import live
class DynamicPerformance(unittest.TestCase):
    def test_play_pause_budgets(self):
        for count in [8,12,14,16]:
            cpus=list(range(count))
            for paused in [False,True]:
                speech,mt=Performance.plan(cpus,paused,True,True,True)
                self.assertFalse(set(speech)&set(mt))
                self.assertEqual(len(speech)+len(mt),count if paused else count-max(1,count//8))
        self.assertEqual(tuple(map(len,Performance.plan(list(range(16)),False,True,True,True))),(7,7))
        self.assertEqual(tuple(map(len,Performance.plan(list(range(16)),True,True,True,True))),(12,4))
        self.assertEqual(tuple(map(len,Performance.plan(list(range(16)),True,False,True,True))),(3,3))
    def test_limits_and_legacy_clock(self):
        with tempfile.TemporaryDirectory() as d:
            clock=Path(d)/'job.pos';dest=Path(d)/'job.perf'
            perf=Performance(clock,dest,True);perf.cpus=list(range(16));applied=[]
            perf.bind=lambda pid,cores:applied.append(cores)
            perf.active=dict(speech=True,translation=True)
            clock.write_text('12.5 1 800 4 0');perf.tick()
            self.assertEqual(len(applied[-1]),7)
            clock.write_text('12.5 1 800 4 1');perf.tick()
            self.assertEqual(len(applied[-1]),12)
            self.assertIn('暂停全速',json.loads(dest.read_text())['mode'])
            self.assertEqual(live.position(clock,None),(12.5,True,800,4))
            clock.write_text('12.5 1 800 4');perf.tick()
            self.assertEqual(len(applied[-1]),7)
            perf.active['translation']=False;perf.tick()
            self.assertEqual(len(applied[-1]),14)
    def test_only_full_gpu_translation_shares_host_cpus_with_cpu_speech(self):
        for cores in ([9],[1,4],[1,4,7,10],list(range(0,32,2))):
            for paused in (False,True):
                for fast in (False,True):
                    args=(cores,paused,fast,True,True)
                    speech,mt=Performance.plan(*args,translation_gpu=True)
                    budget=Performance.plan(cores,paused,fast,True,False)[0]
                    self.assertEqual(speech,budget)
                    self.assertEqual(mt,budget[-2:] if len(budget)>2 else budget[-1:])
                    self.assertEqual(Performance.plan(*args,gpu=True,translation_gpu=True),
                                     Performance.plan(*args,gpu=True))
    def test_assist_requires_idle_fully_offloaded_live_translator(self):
        with tempfile.TemporaryDirectory() as d:
            perf=Performance(Path(d)/'job.pos',Path(d)/'job.perf',True)
            perf.bind=lambda *args:None
            perf.tick()
            data=json.loads(perf.path.read_text('utf-8'))
            self.assertEqual((data['assist_note'],data['assist_done']),('',0))
            perf.set_translation_device('GPU 翻译 33/33 层',True)
            self.assertFalse(perf.can_assist())
            perf.child=Mock(pid=1234)
            perf.child.poll.return_value=None
            self.assertTrue(perf.can_assist())
            with perf.stage('speech',18):
                self.assertTrue(perf.can_assist())
                with perf.stage('translation',1):
                    self.assertFalse(perf.can_assist())
                    with perf.stage('translation',1):
                        self.assertFalse(perf.can_assist())
                    self.assertFalse(perf.can_assist())
                self.assertTrue(perf.can_assist())
            perf.assist_note='GPU 辅助识别'
            perf.assist_done=3
            perf.set_translation_device('GPU 翻译 12/33 层')
            self.assertFalse(perf.can_assist())
            data=json.loads(perf.path.read_text('utf-8'))
            self.assertEqual((data['assist_note'],data['assist_done']),('GPU 辅助识别',3))
            perf.set_translation_device('GPU 翻译 33/33 层',True)
            perf.child.poll.return_value=0
            self.assertFalse(perf.can_assist())
            perf.child.poll.side_effect=OSError('process handle closed')
            self.assertFalse(perf.can_assist())
    def test_overlapping_speech_counts_wall_time_once(self):
        with tempfile.TemporaryDirectory() as d,patch('common.time.monotonic',return_value=0) as now:
            perf=Performance(Path(d)/'job.pos',Path(d)/'job.perf',True)
            perf.bind=lambda *args:None
            perf.tick()
            self.assertEqual(json.loads(perf.path.read_text())['asr_workers'],1)
            perf.asr_workers=2
            # Simulate workers A and B finishing in the order they started.
            first=perf.stage('speech',18)
            second=perf.stage('speech',12)
            first.__enter__()
            now.return_value=2
            second.__enter__()
            now.return_value=5
            first.__exit__(None,None,None)
            self.assertTrue(perf.active['speech'])
            self.assertEqual(perf.seconds['speech'],18)
            now.return_value=6
            perf.tick()
            data=json.loads(perf.path.read_text())
            self.assertEqual((data['asr_workers'],data['asr_seconds'],data['asr_rate']),(2,6,3))
            now.return_value=10
            second.__exit__(None,None,None)
            self.assertFalse(perf.active['speech'])
            self.assertEqual((perf.times['speech'],perf.seconds['speech']),(10,30))
            data=json.loads(perf.path.read_text())
            self.assertEqual((data['asr_seconds'],data['asr_rate']),(10,3))
    def test_failed_and_cancelled_work_never_credits_audio(self):
        with tempfile.TemporaryDirectory() as d,patch('common.time.monotonic',return_value=0) as now:
            perf=Performance(Path(d)/'job.pos',Path(d)/'job.perf',True)
            perf.bind=lambda *args:None
            with perf.stage('speech',10):
                now.return_value=1
                with self.assertRaises(live.Jumped),perf.stage('speech',20):
                    now.return_value=2
                    raise live.Jumped()
                self.assertTrue(perf.active['speech'])
                self.assertEqual(perf.seconds['speech'],0)
                now.return_value=4
            now.return_value=20
            with self.assertRaises(RuntimeError),perf.stage('speech',25):
                now.return_value=21
                raise RuntimeError('ASR failed')
            self.assertFalse(perf.active['speech'])
            self.assertEqual((perf.times['speech'],perf.seconds['speech']),(5,10))
            self.assertEqual(json.loads(perf.path.read_text())['asr_rate'],2)
    def test_measured_work_and_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            clock=Path(d)/'job.pos';clock.write_text('0 1 180 0 1')
            perf=Performance(clock,Path(d)/'job.perf',True)
            with patch.object(perf,'bind'):
                with perf:
                    with perf.stage('speech',18):time.sleep(.01)
                    perf.total=180;perf.completed=18;perf.tick()
                    data=json.loads(perf.path.read_text())
                    self.assertGreater(data['asr_rate'],0)
                    self.assertGreater(data['eta'],0)
                self.assertFalse(perf.thread.is_alive())
if __name__=='__main__':unittest.main()
