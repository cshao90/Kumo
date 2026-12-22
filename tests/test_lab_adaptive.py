"""Paired confidence gating, verified install and dispatch without model weights."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import json, sys, unittest, hashlib
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pkg"))
import acoustic, evidence, haas, lab_models, live, routing


def pair(s="風が強いね", other=None, origin=0.0, conf=0.94):
    t = np.arange(500) / 100.0
    raw = np.zeros((500, 5), "f")
    raw[:, 0] = raw[:, 2] = np.where(
        (t > 0.35) & (t < 0.7 + max(len(s), len(other or s)) * 0.13), 0.97, 0.0
    )
    activity = acoustic.SpeechMap(origin, origin + 5.0, 0.01, raw)
    v = evidence.View(activity, origin, origin + 5.0, np.asarray(raw[::3, 0]), [])
    h = [(round(0.68 + 0.13 * i, 3), c, conf) for i, c in enumerate(s)]
    ctc = [(round(0.52 + 0.13 * i, 3), c, 0.98) for i, c in enumerate(s if other is None else other)]
    sig = [ctc, ["<|ja|>", "<|Speech|>"], origin, origin + 5.0]
    return v, h, sig


def decide(v, h, ctc):
    return routing.screen(h, ctc, v.origin, v.end, v, live.japanese_clean)


class Gate(unittest.TestCase):
    def test_absolute_time_no_drift(self):
        v, h, s = pair(origin=121.75)
        self.assertTrue(routing.eligible(v, 121.75, 126.75))
        answer = decide(v, h, s)
        self.assertTrue(answer.accepted)
        self.assertTrue(answer.phrases[0].exact)
        self.assertEqual(answer.rows[0][2], "風が強いね")
        self.assertGreater(answer.rows[0][0], 122.0)
        self.assertLess(answer.rows[0][1], 123.4)
        answer.rows[0][2] = "changed"
        self.assertNotEqual(answer.rows[0][2], "changed")

    def test_no_laundering_wrong_participant_or_negation(self):
        for h, c in [
            ("私は明日家に戻ります", "彼は明日家に戻ります"),
            ("来年の春に家を出ません", "来年の春に家を出ます"),
            ("今日は朝9時に集合です", "今日は朝7時に集合です"),
        ]:
            self.assertFalse(decide(*pair(h, c)).accepted)
        self.assertFalse(decide(*pair("風が強いね", "風が強くないね")).accepted)

    def test_keep_structured_numbers_and_opposed_roles_out_of_fast_preview(self):
        for haas_text, sense_text in [
            ("数字は15です", "数字は1.5です"),
            ("外は-5度だ", "外は5度だ"),
            ("今の時刻は1230です", "今の時刻は12:30です"),
            ("明日は僕が君に手紙を渡します", "明日は僕に君が手紙を渡します"),
            ("今日は必ず約束を守る", "今日は必ず約束を守らぬ"),
        ]:
            for a, b in ((haas_text, sense_text), (sense_text, haas_text)):
                with self.subTest(a=a, b=b):
                    v, tokens, proof = pair(a, b, conf=.97)
                    result = decide(v, tokens, proof)
                    self.assertFalse(result.accepted)
                    self.assertFalse(any(p.exact or p.safe for p in result.phrases))
                    self.assertFalse(routing.preview(result, v, proof, 0.0, live.japanese_clean))

    def test_signed_numbers_are_not_lost_on_a_match(self):
        for text in ("-5度の朝です", "次は12:30です", "距離は1.5キロです"):
            decision = decide(*pair(text, conf=.97))
            self.assertTrue(decision.accepted)
            self.assertEqual(decision.rows[0][2], text)

    def test_abstain_over_silence_music_and_missing_utterance(self):
        v, h, s = pair()
        s[1] = ["<|ja|>", "<|BGM|>"]
        self.assertFalse(decide(v, h, s).accepted)
        v, h, s = pair()
        v.vad[:] = 0
        self.assertFalse(decide(v, h, s).accepted)
        self.assertFalse(routing.eligible(v, 0.0, 5.0))
        v, h, s = pair()
        v.activity.values[300:390, 0] = v.activity.values[300:390, 2] = 0.85
        v.vad[90:130] = 0.95
        answer = decide(v, h, s)
        self.assertFalse(answer.accepted)
        self.assertEqual(answer.fallback, "uncovered")
        self.assertTrue(routing.preview(answer, v, s, 0.24, live.japanese_clean))
        self.assertEqual(v.readings, [])

    def test_never_preview_embedded_bad_text(self):
        v, h, s = pair("風が強いね", "雪が多いね")
        answer = decide(v, h, s)
        self.assertFalse(answer.accepted)
        self.assertFalse(routing.preview(answer, v, s, 0.0, live.japanese_clean))

    def test_reject_before_model_for_cross_talk_or_change(self):
        v, h, s = pair()
        v.activity.values[60:99, 1] = 0.93
        self.assertFalse(routing.eligible(v, 0.0, 5.0))
        self.assertFalse(decide(v, h, s).accepted)
        p = evidence.Pipeline(Path("missing"), adaptive=True)
        with patch.object(p, "_base", return_value=v), patch.object(p, "prepare_quick") as quick:
            observe = Mock()
            self.assertEqual(
                p.screen(np.zeros(80000, "f"), 0.0, 0.0, 5.0, lambda: None, observe, str), (v, [], None)
            )
            observe.assert_not_called()
            quick.assert_not_called()
        v, h, s = pair("いつもお世話になっております")
        v.activity.values[110:, 3] = v.activity.values[110:, 2]
        v.activity.values[110:, 2] = 0.0
        self.assertFalse(routing.eligible(v, 0.0, 5.0))
        self.assertFalse(decide(v, h, s).accepted)

    def test_refuse_outro_echo_and_incomplete(self):
        for text in ["ご視聴ありがとうございました", "ああああ", "来て来て来て来て", "はい"]:
            with self.subTest(text=text):
                self.assertFalse(decide(*pair(text)).accepted)
        v, h, s = pair()
        self.assertFalse(decide(v, h, []).accepted)
        self.assertFalse(decide(v, h[:2], s).accepted)
        self.assertFalse(decide(v, h[::-1], s).accepted)
        self.assertFalse(decide(*pair(conf=0.48)).accepted)
        h[0] = (float("nan"), "風", 0.99)
        self.assertFalse(decide(v, h, s).accepted)
        v, h, s = pair()
        s[0][-1] = (1.88, "ね", float("nan"))
        self.assertFalse(decide(v, h, s).accepted)

    def test_timing_without_lexical_evidence(self):
        v, h, s = pair()
        s[0][:] = [(t + 1.18, c, p) for t, c, p in s[0]]
        self.assertFalse(decide(v, h, s).accepted)
        self.assertFalse(decide(*pair(other="お元気ですか")).accepted)
        self.assertFalse(routing.anchors([], [(1, 2, 3)]))
        self.assertFalse(routing.anchors([("a", 0.0, 1)] * 421, [("a", 0.0, 1)]))

    def test_single_consumer_preview(self):
        p = live.SpeechPump(None, (0.0, True, 18, 3), 1, 1, set(), None, SimpleNamespace(asr_workers=1))
        p.request = (0, 3)
        self.assertTrue(p.offer_current(0, 3, "first"))
        p.preview = None
        self.assertFalse(p.offer_current(0, 3, "second"))
        p.request = (0, 4)
        self.assertTrue(p.offer_current(0, 4, "after seek"))

    def test_reuses_identical_ctc_window(self):
        model = object.__new__(live.SenseVoiceSmall)
        pcm = np.zeros(9 * 16000, "f")
        with patch.object(model, "decode", return_value=([], [])) as decode:
            obs = model.listen(pcm, 33.0, 35.0, 38.0)
            rows = [[35.6, 36.0, "雨だ"]]
            self.assertEqual(model.recover(pcm, 33.0, 35.0, 38.0, rows, observation=obs), rows)
            self.assertEqual(decode.call_count, 1)
            self.assertEqual(obs[-2:], [33.0, 40.0])
            model.recover(pcm, 33.0, 35.0, 40.0, rows, observation=obs)
            self.assertEqual(decode.call_count, 2)
            self.assertEqual(obs[-2:], [33.0, 42.0])
            self.assertFalse(model.listen(pcm[:10], 0.0, 0.0, 0.005))

    def test_decode_cancellation(self):
        model = object.__new__(haas.Haas)
        model.encode = Mock()
        hits = iter([True, False])

        def test():
            if not next(hits):
                raise live.Jumped()

        pcm = np.zeros(10000, "f")
        with self.assertRaises(live.Jumped):
            model.decode(pcm, 0.0, test)
        model.encode.assert_called_once()
        self.assertEqual(model.decode(pcm[:30], 0.0, test), [])

    def test_synchronous_fallback_reuses_activity(self):
        v, h, s = pair()
        for workers in [0, 1]:
            p = evidence.Pipeline(Path("missing"), workers, True)
            p.quick = Mock()
            p.quick.decode.return_value = h[:1]
            p.independent = Mock()
            p.independent.decode.return_value = []
            data = np.zeros(5 * 16000, "f")
            try:
                with patch.object(p, "_base", return_value=v) as base:
                    actual, seen, ans = p.screen(
                        data, 0.0, 0.0, 5.0, lambda: None, lambda: s, live.japanese_clean
                    )
                    self.assertFalse(ans.accepted)
                    task = p.launch(data, 0.0, 0.0, 5.0, lambda: None, actual)
                    self.assertIs(task.result(), v)
                    self.assertIs(seen, s)
                    base.assert_called_once()
            finally:
                p.close()

    def test_utf8_wordpiece_bytes(self):
        pcs = [
            (0.0, "▁", 1.0),
            (0.08, "<unk>", 1.0),
            (0.16, "<0xE9>", 0.8),
            (0.16, "<0x9B>", 0.9),
            (0.24, "<0xA8>", 0.7),
            (0.24, "▁だ", 0.95),
            (0.32, "<0xE4>", 0.94),
        ]
        self.assertEqual(list(haas.pieces(pcs)), [(0.16, "雨", 0.7), (0.24, "だ", 0.95)])

    def test_shape_normalization(self):
        signal = np.sin(np.arange(24000) * 0.138).astype("f")
        mel = haas.logmel(signal, np.hanning(512).astype("f"), np.eye(128, 257, dtype="f"))
        self.assertEqual(mel.shape, (128, 150))
        self.assertTrue(np.isfinite(mel).all())
        self.assertTrue(np.max(abs(mel.mean(axis=1))) < 0.001)
        with self.assertRaises(ValueError):
            haas.logmel(signal[:2], None, None)

    def test_optional_model_import_and_mismatch(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "KumoData"
            source = root / "local"
            source.mkdir()
            desc = lambda n, text: (n, "archive/" + n, len(text), hashlib.sha256(text).hexdigest())
            files = (desc("base", b"a"),)
            more = (desc("extra", b"b"),)
            (source / "base").write_bytes(b"a")
            with (
                patch.object(lab_models, "FILES", files),
                patch.object(lab_models, "ADAPTIVE", more),
                patch("download.fetch") as net,
            ):
                lab_models.install(base, root / "state", source)
                dest = base / "models"
                self.assertTrue((dest / "acoustic.ready").exists())
                self.assertFalse((dest / "haas.ready").exists())
                with self.assertRaises(ValueError):
                    lab_models.install(base, root / "state", source, True)
                self.assertFalse((dest / "haas.ready").exists())
                (source / "extra").write_bytes(b"b")
                lab_models.install(base, root / "state", source, True)
                self.assertTrue((dest / "haas.ready").is_file())
                self.assertEqual((dest / "extra").read_bytes(), b"b")
                (dest / "extra").write_bytes(b"x")
                with self.assertRaises(ValueError):
                    lab_models.verify(dest, more)
                lab_models.verify(dest, files)
                net.assert_not_called()
            self.assertEqual(set(p.name for p in base.iterdir()), {"models"})
            self.assertFalse((root / "KumoSubtitleLab").exists())

    def test_optional_manifest_offline_requirements(self):
        self.assertEqual(sum(v[2] for v in lab_models.ADAPTIVE), 689244912)
        self.assertEqual(len(lab_models.ADAPTIVE), 8)
        for name, url, size, checksum in lab_models.ADAPTIVE:
            self.assertTrue(name.startswith(lab_models.HAAS_HOME + "/"))
            self.assertIn("c456bae7792f550169e40c6141ce311f112795c7", url)
            self.assertEqual(len(checksum), 64)
            self.assertNotIn("speaker", name)
            self.assertNotIn("..", name)
        self.assertTrue((ROOT / "pkg" / "HAAS-LICENSE.txt").is_file())

    def test_quick_annotation_on_cache_roundtrip(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "0.asr"
            item = [[[0.7, 1.4, "雨だ"]], "", "", "ja", [0, 18], live.RECALL, [], [["quick", 0, 18]]]
            f.write_text(json.dumps(item))
            self.assertEqual(live.speech_record(f, 18), item)
            item[-1][0][2] = 19
            f.write_text(json.dumps(item))
            self.assertEqual(live.speech_record(f, 18), item[:6])
