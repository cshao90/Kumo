"""Concurrency checks for one CPU Whisper model with two inference workers."""
import json
import sys
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import live


class MultiASR(unittest.TestCase):
    def exercise(self, seek=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        video = root / 'clip.wav'
        video.touch()
        status = root / 'job.json'
        clock = status.with_suffix('.pos')
        count = 12
        total = count * live.SPAN
        live.atomic(clock, f'0 1 {total} 0 0')
        media = SimpleNamespace(duration=total * av.time_base, streams=SimpleNamespace(audio=[1]))
        decoder = threading.Lock()
        decoded = []
        observed = threading.Lock()
        running = set()
        starts = []
        simultaneous = []
        first_pair = threading.Barrier(2, timeout=4)
        landed = threading.Event()
        translations = []

        def read_slot(container, track, slot, duration):
            self.assertIs(container, media)
            self.assertTrue(decoder.acquire(blocking=False), 'concurrent seek/decode on shared media')
            try:
                decoded.append(slot)
                # Give the other thread an opportunity to enter read_slot
                # while the shared container is between seek and decode.
                time.sleep(.01 if slot < 2 else .001)
                start = slot * live.SPAN
                return np.full(512, (slot + 1) / 16, 'f'), start, start, start + live.SPAN
            finally:
                decoder.release()

        def transcribe(audio, **kwargs):
            slot = round(float(audio[0]) * 16) - 1
            with observed:
                self.assertNotIn(slot, running)
                running.add(slot)
                starts.append(slot)
                simultaneous.append(frozenset(running))
            try:
                if slot in (0, 1):
                    # Both calls must enter the model before either returns.
                    # This is independent of thread launch order and timing.
                    try:
                        first_pair.wait()
                    except threading.BrokenBarrierError:
                        self.fail(f'two simultaneous calls to Whisper required, saw {starts}')
                if seek is not None:
                    if slot == 1:
                        live.atomic(clock, f'{seek * live.SPAN} 1 {total} 1 0')
                    elif slot == 0:
                        # Keep one inference in flight until the free worker
                        # has actually started recognition at the new clock.
                        self.assertTrue(landed.wait(4), f'seek stalled at {starts}')
                    elif slot == seek:
                        landed.set()
                cue = SimpleNamespace(words=[], start=1, end=2, text=f'台詞{slot}')
                return [cue], SimpleNamespace(language='ja', duration_after_vad=1)
            finally:
                with observed:
                    running.remove(slot)

        def translate(lines, *args):
            translations.extend(lines)
            return [line.replace('台詞', '对白') for line in lines]

        whisper = SimpleNamespace(model=SimpleNamespace(num_workers=2), transcribe=transcribe)
        translator = Mock()
        translator.translate.side_effect = translate
        with (patch.object(av, 'open', return_value=nullcontext(media)),
              patch.object(live.Performance, 'allowed', return_value=list(range(16))),
              patch.object(live.Performance, 'bind'),
              patch.object(live, 'low_memory', return_value=False),
              patch.object(live, 'read_slot', side_effect=read_slot),
              patch.object(live, 'speech_gaps', return_value=[]),
              patch.object(live, 'load_models', return_value=(whisper, translator)) as load):
            live.play(video, 0, status, 'ja', root, 'turbo', 'zh', 'fast', 'cpu')

        load.assert_called_once()
        self.assertEqual(simultaneous[1], {0, 1})
        self.assertEqual(max(map(len, simultaneous)), 2)
        self.assertFalse(running)
        self.assertCountEqual(starts, range(count))
        self.assertCountEqual(decoded, range(count))
        self.assertCountEqual(translations, [f'台詞{i}' for i in range(count)])
        if seek is not None:
            self.assertEqual(starts[2], seek)
            self.assertEqual(simultaneous[2], {0, seek})
            self.assertEqual(translations[0], f'台詞{seek}')

        expected = [[i * live.SPAN + 1, i * live.SPAN + 2, f'对白{i}'] for i in range(count)]
        result = json.loads(status.read_text('utf-8'))
        self.assertTrue(result['done'])
        self.assertEqual(result['ranges'], [[0, total]])
        self.assertEqual(result['rows'], expected)
        self.assertEqual(live.saved_rows(Path(result['file'])), expected)
        perf = json.loads(status.with_suffix('.perf').read_text('utf-8'))
        self.assertEqual(perf['asr_workers'], 2)
        self.assertEqual((perf['asr_done'], perf['asr_total']), (count, count))
        speech = list((root / 'Subtitles').rglob('*.asr'))
        self.assertCountEqual([int(path.stem) for path in speech], range(count))
        for path in speech:
            i = int(path.stem)
            rows = live.speech_record(path, total)[0]
            self.assertEqual(rows, [[i * live.SPAN + 1, i * live.SPAN + 2, f'台詞{i}']])

    def test_two_inferences_share_one_serial_decoder(self):
        self.exercise()

    def test_free_worker_prioritizes_seek_before_older_inference_finishes(self):
        self.exercise(seek=9)
