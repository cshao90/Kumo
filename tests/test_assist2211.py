"""Exercise the CPU + opportunistic GPU scheduler without a CUDA installation."""
import json
import sys
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import live


class AssistScheduling(unittest.TestCase):
    def exercise(self, *, device='gpu-assist', failure=None, full=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        video = base / 'example.wav'
        video.touch()
        status = base / 'job.json'
        count = 16
        total = count * live.SPAN
        live.atomic(status.with_suffix('.pos'), f'0 1 {total} 0 0')
        media = Obj(duration=total * av.time_base, streams=Obj(audio=[1]))
        cuda = (base / 'llama-server.exe', base / 'cuda')
        translator = Mock()
        child = Mock(pid=12345)
        child.poll.return_value = None
        helper = Mock()
        expect_assist = device == 'gpu-assist' and full
        cpu_busy = set()
        cpu_slots, gpu_slots, translated = [], [], []
        lock = threading.Lock()
        two_cpu = threading.Event()
        busy_probe = threading.Event()
        release = threading.Event()
        can_assist = live.Performance.can_assist

        def observe(perf):
            allowed = can_assist(perf)
            with perf.lock:
                if perf.translation_full_gpu and perf.active['translation']:
                    busy_probe.set()
            return allowed

        def read_slot(container, track, slot, duration):
            lo = slot * live.SPAN
            return np.full(512, (slot + 1) / 16, 'f'), lo, lo, lo + live.SPAN

        def result(slot):
            cue = Obj(words=[], start=1, end=2, text=f'台詞{slot}')
            return [cue], Obj(language='ja', duration_after_vad=1, language_probability=.99)

        def cpu(audio, **kwargs):
            slot = round(float(audio[0]) * 16) - 1
            with lock:
                cpu_slots.append(slot)
                cpu_busy.add(slot)
                if 1 in cpu_busy and 2 in cpu_busy:
                    two_cpu.set()
            try:
                # Slot zero starts translation. Both CPU calls for 1 and 2
                # stay in flight until a third worker gets a chance to run.
                if slot in (1, 2):
                    self.assertTrue(release.wait(5), 'no progress while CPU workers were occupied')
                return result(slot)
            finally:
                with lock:
                    cpu_busy.remove(slot)

        def start():
            self.assertTrue(can_assist(translator.performance))
            if failure == 'startup':
                release.set()
                raise MemoryError('insufficient free VRAM')

        def gpu(audio, language, **kwargs):
            slot = round(float(audio[0]) * 16) - 1
            try:
                if not gpu_slots:
                    self.assertTrue(can_assist(translator.performance))
                    with lock:
                        self.assertEqual(cpu_busy, {1, 2})
                self.assertEqual(language, 'ja')
                gpu_slots.append(slot)
                if failure == 'process':
                    raise OSError('GPU helper pipe closed')
                if failure == 'inference':
                    raise MemoryError('out of VRAM during inference')
                return result(slot)
            finally:
                release.set()

        def translate(lines, *args):
            perf = translator.performance
            if not translated:
                self.assertEqual(translator.cuda, cuda)
                perf.child = child
                perf.set_translation_device('GPU 翻译 33/33 层' if full else 'GPU 翻译 12/33 层', full)
                self.assertTrue(two_cpu.wait(3))
                if expect_assist:
                    # Keep translation active across an actual scheduling
                    # decision so an early start is observable.
                    self.assertTrue(busy_probe.wait(3))
                else:
                    release.set()
                helper.start.assert_not_called()
                helper.transcribe.assert_not_called()
            translated.extend(lines)
            return [line.replace('台詞', '对白') for line in lines]

        whisper = Obj(model=Obj(num_workers=2), transcribe=cpu)
        translator.translate.side_effect = translate
        helper.start.side_effect = start
        helper.transcribe.side_effect = gpu
        with (patch.object(av, 'open', return_value=nullcontext(media)),
              patch.object(live.sys, 'platform', 'win32'),
              patch.object(live.Performance, 'allowed', return_value=list(range(16))),
              patch.object(live.Performance, 'bind'),
              patch.object(live.Performance, 'can_assist', observe),
              patch.object(live, 'translation_cuda', return_value=cuda),
              patch.object(live, 'gpu_ready', return_value=True),
              patch.object(live, 'low_memory', return_value=False),
              patch.object(live, 'read_slot', side_effect=read_slot),
              patch.object(live, 'speech_gaps', return_value=[]),
              patch.object(live, 'load_models', return_value=(whisper, translator)) as load,
              patch.object(live, 'GpuHelper', return_value=helper) as make_helper):
            live.play(video, 0, status, 'ja', base, 'turbo', 'zh', 'fast', device)

        load.assert_called_once()
        self.assertEqual(load.call_args.kwargs['workers'], 2)
        if expect_assist:
            make_helper.assert_called_once_with(base, 'turbo')
            helper.start.assert_called_once()
            helper.close.assert_called()
            if failure == 'startup':
                helper.transcribe.assert_not_called()
            elif failure:
                helper.transcribe.assert_called_once()
                self.assertIn(gpu_slots[0], cpu_slots)
            else:
                self.assertTrue(gpu_slots)
        else:
            helper.start.assert_not_called()
            helper.transcribe.assert_not_called()
            if device == 'gpu-mt':
                make_helper.assert_not_called()
        successful = gpu_slots if not failure else []
        self.assertCountEqual(cpu_slots + successful, range(count))
        self.assertCountEqual(translated, [f'台詞{i}' for i in range(count)])
        report = json.loads(status.with_suffix('.perf').read_text('utf-8'))
        self.assertEqual(report['assist_done'], len(successful))
        self.assertEqual((report['asr_done'], report['asr_total']), (count, count))
        self.assertEqual(translator.cuda, cuda)
        self.assertEqual(translator.performance.translation_full_gpu, full)
        state = json.loads(status.read_text('utf-8'))
        self.assertTrue(state['done'])
        self.assertEqual(state['ranges'], [[0, total]])
        expected = [[i * live.SPAN + 1, i * live.SPAN + 2, f'对白{i}'] for i in range(count)]
        self.assertEqual(state['rows'], expected)
        self.assertEqual(live.saved_rows(Path(state['file'])), expected)

    def test_gpu_joins_two_cpu_workers_only_after_translation_is_idle(self):
        self.exercise()

    def test_helper_process_loss_requeues_failed_slot_on_cpu(self):
        self.exercise(failure='process')

    def test_vram_shortage_does_not_stop_cpu_or_gpu_translation(self):
        for stage in ('startup', 'inference'):
            with self.subTest(stage=stage):
                self.exercise(failure=stage)

    def test_partial_translation_keeps_the_gpu_for_translation(self):
        self.exercise(full=False)

    def test_gpu_mt_does_not_create_assist_helper(self):
        self.exercise(device='gpu-mt')
