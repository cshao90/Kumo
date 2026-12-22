"""Optional Japanese captions without speech weights. Local tiny fixtures only."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import download as dl
import lab_models
import live


class TextOnly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.status = self.root / "result.json"
        self.base = self.root / "KumoData"
        self.lab = self.base
        self.models = self.base / "models"
        self.local = self.root / "local"
        self.local.mkdir()
        self.testdata = {dl.SAKURA_FILE: b"sample-S", dl.MT_FILE: b"sample-H"}
        for name, data in self.testdata.items():
            (self.local / name).write_bytes(data)
        self.enterContext(patch.dict(os.environ, {"KUMO_JP_TEXT": "1", "KUMO_JP_PASS": "haas"}))
        self.enterContext(patch.dict(dl.SIZES, {k: len(v) for k, v in self.testdata.items()}))
        for key, path in (("SAKURA_HASH", dl.SAKURA_FILE), ("MT_HASH", dl.MT_FILE)):
            self.enterContext(patch.object(dl, key, hashlib.sha256(self.testdata[path]).hexdigest()))
        self.enterContext(patch.object(lab_models, "install", side_effect=AssertionError("acoustic")))
        self.enterContext(patch.object(dl, "fetch", side_effect=AssertionError("network")))
        self.enterContext(patch.object(live, "load_models", side_effect=AssertionError("speech")))
        self.enterContext(patch.object(live.Performance, "bind"))

    def state(self):
        return json.loads(self.status.read_text("utf-8"))

    def test_both_translation_packages_no_speech_readiness(self):
        self.assertEqual(dl.text_stamp(self.base).parent, self.models)
        for selection in ("duo+sakura+text", "duo+text"):
            with patch.object(dl, "files", side_effect=AssertionError("ASR files")):
                dl.install_selected(self.base, selection, self.status, self.local)
            self.assertTrue(self.state()["done"])
            self.assertFalse((self.models / "duo.ready").exists())
            self.assertFalse((self.models / "turbo.ready").exists())
            self.assertFalse((self.lab / "models" / "acoustic.ready").exists())
            self.assertFalse((self.lab / "models" / "haas.ready").exists())
            self.assertTrue(dl.text_stamp(self.base).is_file())
        self.assertEqual(set(x.name for x in self.models.iterdir()), set(self.testdata) | {"text.verified"})
        with patch.object(dl, "verified", side_effect=AssertionError("rehash")):
            for mt in ("sakura", "hy"):
                dl.check_translation(self.models, "duo", mt)
        with self.assertRaises(FileNotFoundError):
            dl.check(self.models, "duo", mt="sakura")
        (self.models / dl.SAKURA_FILE).write_bytes(b"truncated")
        with self.assertRaises(ValueError):
            dl.check_translation(self.models, "duo", "sakura")
        dl.check_translation(self.models, "duo", "hy")

    def test_downloader_requests_only_one_verified_gguf(self):
        requested = []
        def simulate(path, url, digest, size, report):
            self.assertEqual(path, self.models / dl.SAKURA_FILE)
            self.assertEqual(url, dl.HOST + dl.SAKURA_URL)
            self.assertEqual(digest, dl.SAKURA_HASH)
            self.assertEqual(size, len(self.testdata[dl.SAKURA_FILE]))
            path.write_bytes(self.testdata[dl.SAKURA_FILE])
            requested.append(path)
        with patch.object(dl, "fetch", side_effect=simulate):
            dl.install_selected(self.base, "duo+sakura+text", self.status)
        self.assertEqual(len(requested), 1)
        self.assertTrue(self.state()["done"])

    def test_no_new_asr_markers_on_failure_or_invalid_option(self):
        (self.local / dl.MT_FILE).write_bytes(b"wrong model")
        with self.assertRaises(ValueError):
            dl.install_selected(self.base, "duo+text", self.status, self.local)
        self.assertFalse(dl.text_stamp(self.base).exists())
        for choice in ("duo+original+text", "anime+text", "duo+text+text"):
            with self.assertRaises(ValueError):
                dl.install_selected(self.base, choice, self.status, self.local)
        with patch.dict(os.environ, {"KUMO_JP_TEXT": "0"}):
            with self.assertRaises(ValueError):
                dl.install_selected(self.base, "duo+text", self.status, self.local)
        self.assertFalse(list(self.models.rglob("*.ready")))

    def test_existing_speech_index_not_rewritten(self):
        self.models.mkdir(parents=True)
        marker = self.models / "duo.ready"
        marker.write_bytes(b'{"custom":42}')
        dl.install_selected(self.base, "duo+sakura+text", self.status, self.local)
        self.assertEqual(marker.read_bytes(), b'{"custom":42}')

    def media(self):
        video = self.root / "movie.wav"
        with wave.open(str(video), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            f.writeframes(b"\0" * 320000)
        self.status.with_suffix(".pos").write_text("0 1 10 0 1")
        return video

    def play(self, file, lang="original"):
        live.play(file, 0, self.status, "ja", self.base, "duo", lang, "fast", "cpu",
                  mt="sakura", review="off", lab_root=self.lab, adaptive=True,
                  prefer_jp_text=True, require_jp_text=True)
        return self.state()

    def test_missing_track_reports_next_step_without_trying_asr(self):
        movie = self.media()
        for path in (None, movie.with_suffix(".ja.srt")):
            if path:
                path.write_text("not a subtitle")
            result = self.play(movie)
            self.assertTrue(result["error"])
            self.assertEqual(result["jp_text"], "missing")
            self.assertIn("语音模型", result["message"])
            self.assertNotIn("rows", result)
            self.assertFalse(list(self.lab.rglob("*.asr")))

    def test_original_with_zero_models_then_translation_with_only_one(self):
        movie = self.media()
        original = [[0.6, 1.9, "いつ着きますか。"], [7.1, 8.9, "明日の朝です。"]]
        movie.with_suffix(".ja.srt").write_text(live.srt(original, 2), "utf-8")
        result = self.play(movie)
        self.assertTrue(result["done"])
        self.assertEqual(result["rows"], original)
        self.assertFalse(self.models.exists())
        dl.install_selected(self.base, "duo+sakura+text", self.status, self.local)
        text = {original[0][2]: "什么时候到？", original[1][2]: "明早。"}
        with patch.object(live, "Translator") as fake:
            fake.return_value.translate.side_effect = lambda lines, *a, **kw: [text[s] for s in lines]
            result = self.play(movie, "zh")
        self.assertTrue(result["done"])
        self.assertEqual(result["jp_text"], "external")
        self.assertEqual([s for _, _, s in result["rows"]], list(text.values()))
        self.assertEqual({p.name for p in self.models.iterdir()}, {dl.SAKURA_FILE, "text.verified"})
        self.assertEqual(self.play(movie, "zh")["rows"], result["rows"])
        movie.with_suffix(".ja.srt").unlink()
        self.assertEqual(self.play(movie, "zh")["jp_text"], "missing")
