"""Desktop profiles, optional weights and 2.3.8 cache compatibility."""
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
import download
import lab_models
import live


class DesktopProfiles(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        self.base = root / "KumoData"
        self.base.mkdir()
        self.status = self.base / "status.json"
        self.models = self.base / "models"
        self.trial = root / "KumoSubtitleLab" / "models"
        self.speech = {"turns/onnx/model.onnx": b"turns", "reazon/tokens.txt": b"tokens"}
        self.extra = {"haas/Haas-ja-v1.5-int8/vocab.json": b"vocab"}
        self.content = {**self.speech, **self.extra}
        def entries(keys):
            return tuple((n, n, len(v), hashlib.sha256(v).hexdigest()) for n, v in keys.items())
        self.enterContext(patch.object(lab_models, "FILES", entries(self.speech)))
        self.enterContext(patch.object(lab_models, "ADAPTIVE", entries(self.extra)))
        self.enterContext(patch.dict(os.environ, {"KUMO_JP_PASS": "standard", "KUMO_JP_TEXT": "0",
                                                 "KUMO_REQUIRE_TEXT": "0", "KUMO_REUSE_SPEECH": "0"}))
        self.fetch = self.enterContext(patch.object(
            download, "fetch", side_effect=AssertionError("Unexpected network request")))

    def put(self, root, values):
        for name, payload in values.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(payload)

    def test_existing_choices_do_not_request_any_optional_files(self):
        with patch.object(download, "install") as regular, patch.object(lab_models, "install") as extra:
            for name in ("turbo", "asr", "anime", "duo", "duo+sakura", "duo+original"):
                download.install_selected(self.base, name, self.status)
                regular.assert_called_with(self.base, name, self.status, None)
            extra.assert_not_called()

    def test_text_only_is_not_a_speech_or_repair_request(self):
        with patch.object(download, "install") as regular, patch.object(lab_models, "install") as extra:
            for name in ("duo", "duo+sakura"):
                os.environ.update(KUMO_JP_PASS="haas", KUMO_JP_TEXT="0")
                with self.assertRaises(ValueError):
                    download.install_selected(self.base, name+"+text", self.status)
                regular.assert_not_called()
                os.environ["KUMO_JP_TEXT"] = "1"
                download.install_selected(self.base, name+"+text", self.status)
                regular.assert_called_once_with(self.base, name, self.status, None, translation_only=True)
                regular.reset_mock()
            extra.assert_not_called()

    def test_multilingual_and_anime_do_not_inherit_japanese_preferences(self):
        os.environ.update(KUMO_JP_PASS="haas", KUMO_JP_TEXT="1", KUMO_REQUIRE_TEXT="1", KUMO_REUSE_SPEECH="1")
        for name in ("turbo", "asr", "anime"):
            self.assertEqual(live.player_options(self.base, name), {"lab_root": self.base})

    def test_readonly_trial_weights_keep_official_output_location(self):
        self.put(self.trial, self.content)
        os.environ.update(KUMO_REUSE_SPEECH="1", KUMO_JP_PASS="haas")
        opts = live.player_options(self.base, "duo")
        self.assertEqual(opts["lab_root"], self.base)
        self.assertEqual(opts["optional_models"], self.trial)
        self.assertTrue(opts["adaptive"])
        self.assertFalse(opts["standard_duo"])
        lab_models.install(self.base, self.status, adaptive=True)
        self.assertEqual(list(self.models.iterdir()), [])
        self.assertEqual({p.relative_to(self.trial).as_posix(): p.read_bytes()
                          for p in self.trial.rglob("*") if p.is_file()}, self.content)

    def test_bad_trial_file_is_repaired_in_official_folder_only(self):
        self.put(self.trial, self.content)
        broken = self.trial / "reazon/tokens.txt"
        broken.write_bytes(b"TOKENS")  # same size
        os.environ.update(KUMO_REUSE_SPEECH="1", KUMO_JP_PASS="haas")
        self.fetch.side_effect = lambda path, *a, **kw: path.write_bytes(b"tokens")
        lab_models.install(self.base, self.status, adaptive=True)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(broken.read_bytes(), b"TOKENS")
        self.assertEqual((self.models / "reazon/tokens.txt").read_bytes(), b"tokens")
        self.assertTrue((self.models / "acoustic.ready").exists())
        self.assertTrue((self.models / "haas.ready").exists())

    def test_explicit_import_rejects_bad_source_even_if_trial_is_complete(self):
        self.put(self.trial, self.content)
        os.environ["KUMO_REUSE_SPEECH"] = "1"
        local = self.base.parent / "import"
        self.put(local, {"turns/onnx/model.onnx": b"error"})
        with self.assertRaises(ValueError):
            lab_models.install(self.base, self.status, local, True)
        self.assertFalse((self.models / "acoustic.ready").exists())

    def test_local_base_import_can_reuse_complete_trial(self):
        self.put(self.trial, self.content)
        os.environ["KUMO_REUSE_SPEECH"] = "1"
        local = self.base.parent / "offline"
        self.put(local, {"turbo/config.json": b"present"})
        lab_models.install(self.base, self.status, local, True)
        self.assertEqual(list(self.models.iterdir()), [])

    def test_text_fingerprint_overrides_stale_speech_fingerprint(self):
        self.put(self.models, {download.MT_FILE: b"new"})
        actual = (self.models / download.MT_FILE).stat()
        digest = hashlib.sha256(b"new").hexdigest()
        old = self.models / "duo.ready"
        old.write_text(json.dumps({download.MT_FILE: [3, 1, digest]}))
        download.text_stamp(self.base).write_text(json.dumps({
            download.MT_FILE: [3, actual.st_mtime_ns, digest]}))
        with patch.object(download, "verified", side_effect=AssertionError("Redundant file hash")), \
             patch.object(download, "MT_HASH", digest):
            for _ in range(3):
                download.check_translation(self.models, "duo")
        self.assertEqual(json.loads(old.read_text())[download.MT_FILE][1], 1)

    def test_existing_translator_stamp_is_shared_across_all_legacy_profiles(self):
        self.put(self.models, {download.MT_FILE: b"new"})
        info = (self.models / download.MT_FILE).stat()
        digest = hashlib.sha256(b"new").hexdigest()
        with patch.object(download, "MT_HASH", digest), patch.object(
                download, "verified", wraps=download.verified) as verify:
            for profile in ("anime", "asr", "turbo", None):
                if profile:
                    stamp = self.models / (profile+".ready")
                    stamp.write_text(json.dumps({download.MT_FILE: [3, info.st_mtime_ns, digest]}))
                download.text_stamp(self.base).unlink(missing_ok=True)
                for _ in range(3):
                    download.check_translation(self.models, "duo")
                if profile:
                    stamp.unlink()
                    verify.assert_not_called()
                else:
                    self.assertEqual(verify.call_count, 1)
                self.assertFalse((self.models / "duo.ready").exists())

    def test_old_duo_export_without_advanced_models(self):
        track = self.base / "音声.wav"
        with wave.open(str(track), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            stream.writeframes(b"\0" * 320000)
        self.status.with_suffix(".pos").write_text("0 1 10 0 1", encoding="ascii")
        stat = track.stat()
        tag = f"{track.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|0|ja|duo|jp238"
        key = hashlib.sha256(tag.encode()).hexdigest()[:16]
        old = self.base / "Subtitles" / f"{track.stem}.{key}.speech236.original.srt"
        old.parent.mkdir()
        saved = "1\n00:00:01,000 --> 00:00:04,000\n駅はどこですか？\n\n".encode("utf-8")
        old.write_bytes(saved)
        with patch.object(live, "load_models", side_effect=AssertionError("Unexpected recognition")), \
             patch("evidence.Pipeline", side_effect=AssertionError("Unexpected optional models")):
            for prefer in ("0", "1"):
                os.environ["KUMO_JP_TEXT"] = prefer
                opts = live.player_options(self.base, "duo")
                self.assertTrue(opts["standard_duo"])
                self.assertNotIn("optional_models", opts)
                live.play(track, 0, self.status, "ja", self.base, "duo", "original",
                          "fast", "cpu", **opts)
                state = json.loads(self.status.read_text(encoding="utf-8-sig"))
                self.assertTrue(state["done"])
                self.assertIn("駅はどこですか", str(state["rows"]))
                self.assertEqual(state["listen_key"], key)
                self.assertNotIn("listen", state)
                self.assertEqual(old.read_bytes(), saved)
                self.assertEqual(list(old.parent.glob("*.srt")), [old])


if __name__ == "__main__":
    unittest.main()
