"""Exercise the real caption scheduler while Whisper and translation run at different speeds."""
import json
import sys
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import live


class FullPrefetch(unittest.TestCase):
    count = 45

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / 'clip.wav'
        self.video.touch()
        self.status = self.root / 'job.json'
        self.clock = self.status.with_suffix('.pos')
        self.total = self.count * live.SPAN

    def position(self, slot=0, *, full=True, paused=False, epoch=0):
        live.atomic(self.clock, f'{slot * live.SPAN} {int(full)} {self.total} {epoch} {int(paused)}')

    def exercise(self, *, paused=False, seek=None, limited=False):
        self.position(full=not limited, paused=paused)
        media = SimpleNamespace(duration=self.total * av.time_base,
                                streams=SimpleNamespace(audio=[object()]))
        speech = []
        translations = []
        translating = threading.Event()
        lock = threading.Lock()
        completed = threading.Event()
        seen_while_limited = []
        unrestricted = threading.Event()
        if not limited:
            unrestricted.set()

        def read_slot(media, track, slot, total):
            start = slot * live.SPAN
            # Encode the slot in the signal, so the recognizer can report its
            # own order independently of the demuxer's seek order.
            return np.full(512, (slot + 8) / 64, 'f'), start, start, start + live.SPAN

        def infer(audio, **kwargs):
            self.assertTrue(lock.acquire(blocking=False), 'concurrent access to one Whisper model')
            try:
                slot = round(float(audio[0]) * 64) - 8
                speech.append(slot)
                if not unrestricted.is_set():
                    seen_while_limited.append(slot)
                if slot == 1:
                    self.assertTrue(translating.wait(4), 'translation waited for all speech')
                    if seek is not None:
                        # Change the clock mid-inference, while the translator
                        # is still busy with the pre-seek caption.
                        self.position(seek, epoch=1)
                segment = SimpleNamespace(words=[], start=1, end=2, text=f'台詞{slot}')
                return [segment], SimpleNamespace(language='ja', duration_after_vad=1)
            finally:
                lock.release()

        # Observe actual commits, not merely a queue of scheduled futures.
        atomic = live.atomic
        written = set()

        def commit(path, text):
            atomic(path, text)
            if path.suffix == '.asr':
                written.add(int(path.stem))
                if len(written) == self.count:
                    completed.set()

        def translate(lines, *args, **kwargs):
            if not translations:
                translating.set()
                if not limited:
                    self.assertTrue(completed.wait(5), f'ASR stopped at {speech} while translating')
                    self.assertEqual(written, set(range(self.count)))
                    files = (self.root / 'Subtitles').rglob('*.asr')
                    self.assertEqual(sum(live.speech_record(f) is not None for f in files), self.count)
            translations.extend(lines)
            if limited and len(translations) == 35:
                # The limited fast mode permits the current slot and 34 ahead.
                unrestricted.set()
                self.position(full=True)
            return [line.replace('台詞', '对白') for line in lines]

        model = Mock()
        model.transcribe.side_effect = infer
        translator = Mock()
        translator.translate.side_effect = translate
        # If a regression leaves the limited reader idle before slot 34, let
        # playback finish and report the incomplete window rather than hang.
        if limited:
            # A slow filesystem can take several seconds to commit 35 records.
            # Never attribute the watchdog's own full-mode writes to the reader.
            timed_out = threading.Event()

            def release_stalled_reader():
                if not unrestricted.is_set():
                    timed_out.set()
                    self.position(full=True)

            watchdog = threading.Timer(30, release_stalled_reader)
            watchdog.start()
            self.addCleanup(watchdog.join)
            self.addCleanup(watchdog.cancel)
        with (patch.object(av, 'open', return_value=nullcontext(media)),
              patch.object(live.sys, 'platform', 'win32'),
              patch.object(live, 'atomic', side_effect=commit),
              patch.object(live, 'read_slot', side_effect=read_slot),
              patch.object(live, 'speech_gaps', return_value=[]),
              patch.object(live, 'low_memory', return_value=False),
              patch.object(live, 'gpu_ready', return_value=True),
              patch.object(live, 'cuda_runtime', return_value=(Mock(), 'int8_float16')),
              patch.object(live, 'check'),
              patch.object(live, 'load_speech', return_value=model) as load,
              patch.object(live, 'Translator', return_value=translator),
              patch.object(live.Performance, 'allowed', return_value=list(range(16))),
              patch.object(live.Performance, 'bind')):
            live.play(self.video, 0, self.status, 'ja', self.root, 'turbo', 'zh', 'fast', 'gpu-asr')

        self.assertEqual(load.call_count, 1)
        self.assertIn('cuda', load.call_args.args)
        self.assertEqual(sorted(speech), list(range(self.count)), 'missing or duplicate inference')
        if seek is not None:
            self.assertEqual(speech[:3], [0, 1, seek])
        if limited:
            self.assertFalse(timed_out.is_set(), 'did not complete 35 translations before watchdog')
            self.assertTrue(unrestricted.is_set())
            self.assertEqual(sorted(seen_while_limited), list(range(35)))
        result = json.loads(self.status.read_text('utf-8'))
        self.assertTrue(result['done'])
        self.assertEqual(result['ranges'], [[0, self.total]])
        self.assertEqual(result['rows'], [[n * live.SPAN + 1, n * live.SPAN + 2, f'对白{n}']
                                          for n in range(self.count)])
        self.assertEqual(live.saved_rows(Path(result['file'])), result['rows'])

    def test_playing_prefetches_past_old_limits(self):
        self.exercise()

    def test_paused_prefetches_past_old_limits(self):
        self.exercise(paused=True)

    def test_seek_prioritizes_new_position_while_translation_is_blocked(self):
        self.exercise(seek=37)

    def test_limited_mode_respects_window_until_whole_movie_enabled(self):
        self.exercise(limited=True)
