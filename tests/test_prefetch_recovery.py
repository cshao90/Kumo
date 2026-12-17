import errno
import json
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import live


class PrefetchRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.status = self.root / 'job.json'
        self.clock = self.status.with_suffix('.pos')
        self.clock.write_text('0 1 36 0 0')

    def test_corrupt_speech_is_not_indexed_as_ready(self):
        path = self.root / '0.asr'
        for row in ([False, 2, 'ok'], [1, float('inf'), 'ok'], [1, 2, None],
                    [1, 2, ''], [1, 50, 'wrong slot'], [2, 1, 'reversed']):
            path.write_text(json.dumps([[row], '', '', 'ja', [0, 18], live.RECALL]))
            self.assertIsNone(live.speech_record(path), row)
        path.write_text(json.dumps([[], '', '', None, [0, 18], live.RECALL]))
        self.assertIsNotNone(live.speech_record(path))

    def test_corrupt_translation_reuses_verified_speech_and_other_translations(self):
        video = self.root / 'test.wav'
        video.touch()
        model = Mock()
        model.transcribe.return_value = ([Obj(words=[], start=1, end=2, text='はい')],
                                         Obj(language='ja', duration_after_vad=1))
        translator = Mock()
        translator.translate.return_value = ['好']
        media = Obj(duration=36 * av.time_base, streams=Obj(audio=[object()]))

        def audio(media, track, slot, total):
            lo = slot * live.SPAN
            return np.ones(512, 'f'), lo, lo, lo + live.SPAN

        def play():
            live.play(video, 0, self.status, 'ja', self.root, 'turbo', 'zh', 'fast', 'cpu')
            return json.loads(self.status.read_text('utf-8'))

        with (patch.object(av, 'open', side_effect=lambda *a, **k: nullcontext(media)),
              patch.object(live, 'read_slot', side_effect=audio),
              patch.object(live, 'speech_gaps', return_value=[]),
              patch.object(live, 'check'),
              patch.object(live, 'load_models', return_value=(model, translator)) as load,
              patch.object(live, 'Translator', return_value=translator),
              patch.object(live, 'low_memory', return_value=False),
              patch.object(live.Performance, 'bind')):
            initial = play()
            self.assertEqual(initial['rows'], [[1, 2, '好'], [19, 20, '好']])
            part = next((self.root / 'Subtitles').rglob('0.json'))
            for limits, rows in ((['bad', 'limits'], []), ([0, 18], [[1, 2, 'はい', None]]),
                                 ([0, 18], [['0', '1', 'はい', '好']]),
                                 ([0, float('nan')], [])):
                Path(initial['file']).unlink()
                part.write_text(json.dumps(dict(limits=limits, rows=rows, lang='ja')))
                translator.translate.reset_mock()
                self.assertEqual(play()['rows'], initial['rows'])
                translator.translate.assert_called_once()
            load.assert_called_once()
            self.assertEqual(model.transcribe.call_count, 2)

    def test_decode_error_in_old_slot_does_not_block_new_seek(self):
        first, second = (0, True, 36, 0), (18, True, 36, 1)
        for error in (av.error.InvalidDataError, av.error.EOFError):
            self.clock.write_text('0 1 36 0 0')
            calls = []
            known = set()
            perf = Obj(asr_done=0)

            def infer(slot, *_):
                calls.append(slot)
                if slot == 0:
                    live.atomic(self.clock, '18 1 36 1 0')
                    raise error(1, 'bad packet')
                live.atomic(self.root / '1.asr', json.dumps([[], '', '', None, [18, 36], live.RECALL]))

            with live.SpeechPump(self.clock, first, 2, 34, known, infer, perf) as pump:
                self.assertIsNone(pump.read(0, first, self.root / '0.asr'))
                self.assertEqual(pump.read(1, second, self.root / '1.asr')[4], [18, 36])
                with self.assertRaisesRegex(RuntimeError, '第 1 段音频解码失败'):
                    pump.read(0, second, self.root / '0.asr')
            self.assertEqual(calls, [0, 1])
            self.assertEqual(known, {1})
            self.assertEqual(perf.asr_done, 1)

    def test_disk_and_model_errors_reach_waiting_reader(self):
        state = (0, True, 36, 0)
        for exc in (OSError(errno.ENOSPC, 'disk full'), RuntimeError('model failed'),
                    av.error.MemoryError(errno.ENOMEM, 'ffmpeg out of memory')):
            infer = Mock(side_effect=exc)
            with live.SpeechPump(self.clock, state, 2, 34, set(), infer, Obj(asr_done=0)) as pump:
                with self.assertRaises(type(exc)) as raised:
                    pump.read(0, state, self.root / '0.asr')
                self.assertIs(raised.exception, exc)
            infer.assert_called_once()
