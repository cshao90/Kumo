"""Model routing and cache boundaries with no model weights or GPU required."""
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


class LiveModels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.video = self.base / 'clip.wav'
        self.video.touch()
        self.status = self.base / 'job.json'
        self.status.with_suffix('.pos').write_text('0 1 36 0 0')
        media = Obj(duration=36 * av.time_base, streams=Obj(audio=[object()]))
        self.cuda = (self.base / 'llama.exe', self.base / 'cuda')
        self.model = Mock()
        self.model.model.num_workers = 2

        def decode(container, track, n, total):
            lo = n * live.SPAN
            # Extra overlap must not shift Anime Whisper's VAD timestamps.
            audio = np.full(20 * live.RATE, .2, 'f')
            start = 2 * live.RATE if n else 0
            audio[start+live.RATE:start+live.RATE*3//2] = .8
            audio[start+2*live.RATE:start+3*live.RATE] = .8
            return audio, max(0, lo - 2), lo, lo + 18

        def infer(samples, language, **opts):
            # Untimed model output deliberately gives unusable timestamps.
            start, end = (0, 99) if opts.get('without_timestamps') else (4, 5)
            cue = Obj(start=start, end=end, words=[], text='こんにちは')
            return [cue], Obj(duration_after_vad=1, language=language or 'ja', language_probability=1)

        def translator(folder, threads, cancel, mt='hy'):
            engine = Mock()
            engine.translate.side_effect = lambda lines, *rest: [mt + '-' + rest[-1]] * len(lines)
            self.engines.append(engine)
            return engine

        self.engines = []
        self.model.transcribe.side_effect = infer
        self.enterContext(patch.object(av, 'open', side_effect=lambda *a, **k: nullcontext(media)))
        self.enterContext(patch.object(live.sys, 'platform', 'win32'))
        self.enterContext(patch.object(live.Performance, 'allowed', return_value=list(range(16))))
        self.enterContext(patch.object(live.Performance, 'bind'))
        self.enterContext(patch.object(live, 'low_memory', return_value=False))
        self.enterContext(patch.object(live, 'speech_gaps', return_value=[]))
        self.read = self.enterContext(patch.object(live, 'read_slot', side_effect=decode))
        self.enterContext(patch.object(live, 'cuda_runtime', return_value=(Mock(), 'int8_float16')))
        self.enterContext(patch.object(live, 'vram_available', return_value=8 * 1024**3))
        self.probe = self.enterContext(patch.object(live, 'translation_cuda', return_value=self.cuda))
        self.available = self.enterContext(patch.object(live, 'gpu_ready', return_value=True))
        self.helper = self.enterContext(patch.object(live, 'GpuHelper'))
        self.load = self.enterContext(patch.object(live, 'load_speech', return_value=self.model))
        self.check = self.enterContext(patch.object(live, 'check'))
        self.make_translation = self.enterContext(patch.object(live, 'Translator', side_effect=translator))
        def detect(samples, opts):
            edges = np.flatnonzero(np.diff(np.r_[False, samples > .5, False]))
            return [dict(start=a, end=b) for a,b in edges.reshape(-1,2)
                    if b-a >= opts.min_speech_duration_ms * live.RATE / 1000]
        self.vad = self.enterContext(patch('faster_whisper.vad.get_speech_timestamps', side_effect=detect))

    def play(self, mode='turbo', source='auto', target='zh', mt='hy', device='cpu'):
        live.play(self.video, 0, self.status, source, self.base, mode, target, 'fast', device, mt)
        state = json.loads(self.status.read_text('utf-8'))
        self.assertTrue(state['done'])
        self.assertEqual(state['ranges'], [[0, 36]])
        if state['rows']:
            self.assertEqual(live.saved_rows(Path(state['file'])), state['rows'])
        return state

    def test_anime_silero_times_and_fixed_japanese_on_gpu(self):
        state = self.play(mode='anime', mt='sakura', device='gpu-both')
        self.assertEqual(state['rows'], [[a, b, 'sakura-zh']
                                         for a, b in ((1, 1.5), (2, 3), (19, 19.5), (20, 21))])
        self.check.assert_called_once_with(self.base / 'models', 'anime', False, mt='sakura')
        self.assertIn('cuda', self.load.call_args.args)
        self.assertEqual(self.load.call_args.kwargs['workers'], 2)
        self.assertEqual(self.engines[0].cuda, self.cuda)
        self.assertEqual(self.vad.call_count, 2)
        for call in self.vad.call_args_list:
            self.assertGreater(len(call.args[0]), 18 * live.RATE)
            self.assertLessEqual(call.args[1].max_speech_duration_s, 6)
        self.assertEqual(self.model.transcribe.call_count, 4)
        for call in self.model.transcribe.call_args_list:
            opts = call.kwargs
            self.assertEqual(opts['language'], 'ja')
            self.assertTrue(opts['without_timestamps'])
            self.assertFalse(opts['word_timestamps'])
            self.assertFalse(opts['vad_filter'])
            self.assertFalse(opts['condition_on_previous_text'])
            self.assertNotIn('initial_prompt', opts)
            self.assertEqual((opts['repetition_penalty'], opts['no_repeat_ngram_size']), (1., 0))
            self.assertLess(len(call.args[0]), 2 * live.RATE)

    def test_short_reply_at_quiet_boundary_is_recognized_once(self):
        cut = 17.95
        for center in (17.94, 17.95, 17.96):
            audio = np.zeros(36 * live.RATE, 'f')
            a,b = round((center-.08)*live.RATE),round((center+.08)*live.RATE)
            audio[a:b] = .8
            first = list(live.anime_windows(audio[:25*live.RATE], 0, 0, cut))
            second = list(live.anime_windows(audio[14*live.RATE:], 14, cut, 36))
            self.assertEqual(len(first)+len(second), 1)
            self.assertEqual(bool(first), center<cut)
            samples,start,end = (first+second)[0]
            self.assertEqual(np.count_nonzero(samples), b-a)
            self.assertEqual((start,end), (round(center-.08,3),cut) if first
                             else (cut,round(center+.08,3)))
            self.assertTrue(live.valid_slot([[start,end,'はい']], [0,cut] if first else [cut,36], 'ja', 3))

    def test_deep_seek_with_background_previews_vad_suffix_before_prefix(self):
        self.status.with_suffix('.pos').write_text('14.2 1 36 1 0')
        self.model.model.num_workers = 1
        order = []
        previews = []
        audio = np.full(18 * live.RATE, .003, 'f')
        for i in range(9):
            audio[2*i*live.RATE:2*i*live.RATE+live.RATE//2] = .6+i*.04
        self.assertIsNone(live.seek_split(audio,0,0,18,14.2))
        def decode(container, track, n, total):
            return (audio if not n else np.zeros_like(audio)), 18*n, 18*n, 18*n+18
        self.read.side_effect = decode
        infer = self.model.transcribe.side_effect
        def record(samples, **kwargs):
            order.append(round((float(samples.max())-.6)/.04))
            return infer(samples, **kwargs)
        self.model.transcribe.side_effect = record
        offer = live.SpeechPump.offer
        def preview(pump, slot, epoch, data):
            previews.append((order.copy(),data[0][0][0]))
            offer(pump,slot,epoch,data)
        with patch.object(live.SpeechPump, 'offer', preview):
            state = self.play(mode='anime', target='original')
        self.assertEqual(previews, [([7,8],14)])
        self.assertEqual(order, [7,8]+list(range(7)))
        self.assertEqual(self.vad.call_count,1)
        self.assertEqual([row[0] for row in state['rows']], list(range(0,18,2)))

    def test_sakura_reuses_japanese_speech_but_has_its_own_translated_files(self):
        first = self.play(mode='asr', source='ja')
        self.assertEqual(first['rows'][0][2], 'hy-zh')
        self.assertTrue(self.model.transcribe.call_args.kwargs['word_timestamps'])
        self.check.reset_mock()
        second = self.play(mode='asr', mt='sakura', device='gpu-mt')
        self.check.assert_called_once_with(self.base / 'models', 'asr', translation_only=True, mt='sakura')
        self.assertEqual(second['rows'][0][2], 'sakura-zh')
        self.assertEqual(self.engines[-1].cuda, self.cuda)
        traditional = self.play(mode='asr', target='zh-Hant', mt='sakura')
        self.assertEqual(traditional['rows'][0][2], 'sakura-zh-Hant')
        self.assertEqual(len({first['file'], second['file'], traditional['file']}), 3)
        self.check.reset_mock()
        self.assertEqual(self.play(mode='asr', source='ja')['file'], first['file'])
        self.assertEqual(self.play(mode='asr', source='ja', mt='sakura')['file'], second['file'])
        self.check.assert_not_called()
        self.load.assert_called_once()
        self.assertEqual(self.model.transcribe.call_count, 2)
        self.assertEqual(len(list(self.base.rglob('*.asr'))), 2)

    def test_sakura_auto_is_japanese_and_never_reuses_multilingual_auto(self):
        self.play()
        self.assertIsNone(self.model.transcribe.call_args.kwargs['language'])
        self.model.transcribe.reset_mock()
        self.available.return_value = False
        self.probe.return_value = None
        output = self.play(mt='sakura', device='auto')
        self.assertEqual(self.model.transcribe.call_count, 2)
        self.assertTrue(all(c.kwargs['language'] == 'ja' for c in self.model.transcribe.call_args_list))
        self.assertIsNone(self.engines[-1].cuda)
        self.assertNotIn('cuda', self.load.call_args.args)
        anime = self.play(mode='anime', mt='sakura', device='auto')
        self.assertNotEqual(anime['file'], output['file'])
        self.assertEqual(len(list(self.base.rglob('*.asr'))), 6)

    def test_original_skips_translation_initialization_and_model_check(self):
        for mode, source, device, expected in [('anime', 'auto', 'gpu-assist', 'ja'),
                                               ('turbo', 'en', 'gpu-asr', 'en')]:
            with self.subTest(mode=mode):
                state = self.play(mode, source, 'original', 'sakura', device)
                self.assertEqual(state['rows'][0][2], 'こんにちは')
                self.assertEqual(self.model.transcribe.call_args.kwargs['language'], expected)
                self.check.assert_called_once_with(self.base / 'models', mode, True)
                self.check.reset_mock()
                self.make_translation.assert_not_called()
                self.probe.assert_not_called()
                self.helper.assert_not_called()

    def test_assist_uses_selected_model_and_skips_silent_slots(self):
        self.vad.side_effect = None
        self.vad.return_value = []
        result = self.play(mode='anime', mt='sakura', device='gpu-assist')
        self.helper.assert_called_once_with(self.base, 'anime')
        self.helper.return_value.start.assert_not_called()
        self.check.assert_called_once_with(self.base / 'models', 'anime', False, mt='sakura')
        self.assertEqual(self.load.call_args.kwargs['workers'], 2)
        self.assertNotIn('cuda', self.load.call_args.args)
        self.model.transcribe.assert_not_called()
        self.assertEqual(result['rows'], [])

    def test_reject_unsupported_language_and_model_combinations_before_loading(self):
        for kwargs in (dict(mode='anime', source='en'), dict(mode='anime', source='en', target='original'),
                       dict(mt='sakura', source='fr'), dict(mt='sakura', target='ja'),
                       dict(mt='unknown'), dict(mode='unknown')):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.play(**kwargs)
        self.check.assert_not_called()
        self.load.assert_not_called()
        self.make_translation.assert_not_called()
