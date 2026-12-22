from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
import json
import wave

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / name) for name in ("pkg", "lab")]
import oracle, evidence, live


class ReferenceOnly(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.video = self.root / "sound.wav"
        with wave.open(str(self.video), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            f.writeframes(bytes(16000 * 2 * 2))
        self.content = [[0.4, 1.6, "今日は晴れです"]]
        self.video.with_suffix(".ref").write_text(json.dumps(self.content), "utf-8")
        self.video.with_suffix(".cn").write_text("forbidden target", "utf-8")
        self.identity = (
            "|".join((live.JP_TIMING_REVISION, evidence.REVISION, evidence.ADAPTIVE_REVISION)),
            live.RECALL,
            live.SPAN,
            live.valid_slot,
        )

    def test_single_reference_protected(self):
        dest = self.root / "work"
        oracle.populate([self.video], dest, self.identity)
        with self.assertRaises(ValueError):
            oracle.populate([self.video], dest, self.identity)
        (txt,) = list(dest.rglob("*.asr"))
        self.assertEqual(live.speech_record(txt, 2.0)[0], self.content)
        self.assertNotIn("forbidden", txt.read_text("utf-8"))

    def test_all_or_nothing(self):
        dest = self.root / "work"
        with self.assertRaises(ValueError):
            oracle.populate([self.video, self.video], dest, self.identity)
        self.video.with_suffix(".ref").write_text(json.dumps([[0, 18, "文"]]))
        with self.assertRaises(ValueError):
            oracle.populate([self.video], dest, self.identity)
        self.assertFalse(dest.exists())
