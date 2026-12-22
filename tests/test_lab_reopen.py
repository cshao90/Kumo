"""No model, recording or network required. Test replay of a two-line reply."""

import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
import wave

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / name) for name in ("pkg", "lab")]
import evidence, live, reopen


class ReopenTranslated(unittest.TestCase):
    def test_nested(self):
        events = [[0.61, 1.28, 8]]
        rows = [[0.25, 1.88, "要走吗"], [0.61, 1.28, "嗯"]]
        self.assertEqual(reopen.nested(rows, events), 1)
        with self.assertRaises(ValueError):
            reopen.nested(rows[:1], events)
        reopen.check_rows([[0.2501, 1.88, "要走吗"]], rows[:1])
        with self.assertRaises(ValueError):
            reopen.check_rows([[0.252, 1.88, "要走吗"]], rows[:1])

    def test_reopen_srt_and_meta_without_speech_cache(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "silence.wav"
            with wave.open(str(audio), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                f.writeframes(bytes(16000 * 2 * 2))
            stat = audio.stat()
            tag = f"{audio.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|0|ja|duo|{live.JP_TIMING_REVISION}|"
            tag += f"{evidence.REVISION}|{evidence.ADAPTIVE_REVISION}|{live.RECALL}|sakura-lab-stable1|proof4|natural|on|"
            key = hashlib.sha256(tag.encode()).hexdigest()[:16]
            result = root / "silence-zh.json"
            rows = [[0.25, 1.88, "要走吗"], [0.61, 1.28, "嗯"]]
            events = [[0.61, 1.28, 8]]
            dest = root / "Subtitles" / ("silence." + key + ".zh.srt")
            cache = dest.parent / ".cache" / key
            cache.mkdir(parents=True)
            dest.write_text(live.srt(rows, 2), "utf-8")
            meta = dict(stamp=dest.stat().st_mtime_ns, listen=events, total=3, fallback=0, changed=0)
            (cache / "review.meta").write_text(json.dumps(meta))
            data = dict(
                rows=rows, done=True, review_total=3, review_done=3, review_fallback=0, listen=events,
                file=str(dest),
            )
            result.write_text(json.dumps(data))
            check = reopen.restore(audio, root, live, experimental=True, adaptive=True)
            self.assertEqual(check, dict(reopened=1, marks=1, cues=2, replies=1))
            self.assertEqual(json.loads((cache / "review.meta").read_text()), meta)
            self.assertEqual(len(list(cache.rglob("*"))), 1)
