"""DSP, alignment, integrity and cancellation tests. No media or model files."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from dataclasses import replace
import itertools, sys, json, unittest
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pkg"))
import acoustic, agreement as g, live, contextual, evidence, lab_models, transducer


def reading(engine, text, t=0.8, p=0.95, step=0.12, window=0.0):
    return g.Reading(engine, window, tuple(g.Point(t + i * step, c, p) for i, c in enumerate(text)))


def activity(end=10.0):
    x = np.zeros((round(end * 100), 5), "f")
    x[:, 0] = x[:, 2] = 0.95
    return acoustic.SpeechMap(0.0, end, 0.01, x)


class Sound(unittest.TestCase):
    def test_tiles_follow_physical_source_despite_permutation(self):
        a = np.zeros((589, 7), "f")
        a[:, 1] = 1.0
        b = np.zeros_like(a)
        b[:300, 3] = 1.0
        b[300:, 2] = 1.0
        m = acoustic.combine_tiles([(0.0, a), (5.0, b)], 37.0, 15.0)
        self.assertEqual(m.stats(37.0, 39.0)[2], m.stats(45.0, 46.0)[2])
        self.assertNotEqual(m.stats(45.0, 46.0)[2], m.stats(48.0, 49.0)[2])
        self.assertEqual(m.runs(channel=-1), [])
        self.assertEqual(len(m.changes(37.0, 52.0)), 1)
        self.assertAlmostEqual(m.changes(37.0, 52.0)[0], 47.1, delta=0.1)

    def test_alternative_labels_are_not_joint_speech(self):
        p = np.zeros((589, 7), "f")
        p[:, 1] = p[:, 2] = 0.5
        m = acoustic.combine_tiles([(0.0, p)], 0.0, 0.53)
        self.assertFalse(m.runs(channel=-1))
        self.assertEqual(m.stats(0.0, 0.5)[1], 0)
        self.assertLessEqual(m.runs()[0].end, 0.53)

    def test_powerset_speech_is_not_silence(self):
        p = np.zeros((589, 7), "f")
        p[:, 4] = 1.0
        m = acoustic.combine_tiles([(0.0, p)], 10.0, 1.2)
        self.assertEqual(len(m.runs(channel=-1)), 1)
        self.assertGreater(m.stats(10.0, 11.0)[1], 0.9)
        self.assertFalse(m.changes(10.0, 11.0))
        self.assertFalse(len(m.frames(0.0, 9.0)))
        self.assertFalse(len(m.frames(11.8, 12.0)))

    def test_empty_and_invalid(self):
        self.assertFalse(acoustic.combine_tiles([], 100.0, 0).runs())
        for p in [np.empty((0, 7)), np.zeros((1, 8)), np.full((1, 7), float("nan"))]:
            with self.assertRaises(ValueError):
                acoustic.combine_tiles([(0, p)], 0, 1.0)

    def test_stable_step_does_not_add_empty_or_duplicate_decodes(self):
        for edge, duration in itertools.product(
            (0.0, 1.7, 17.95, 19.2), (0.03, 0.6, 5.0, 12.0, 18.0, 20.0)
        ):
            for hop, size in [(2, 3.2), (4, 6.0)]:
                seq = list(evidence.grid(edge, edge + duration, edge, edge + duration, hop, size))
                self.assertEqual(len(seq), len(set(seq)))
                self.assertTrue(
                    all(edge <= a < b <= edge + duration + 1e-8 and b - a <= size + 0.001 for a, b in seq)
                )

    def test_fbank_silence_and_tone(self):
        for v in [np.zeros(16000, "f"), np.cos(np.arange(16000) * 0.17).astype("f")]:
            y = transducer.features(v)
            self.assertEqual(y.shape, (100, 80))
            self.assertTrue(np.isfinite(y).all())
            if not v.any():
                self.assertAlmostEqual(float(y.max()), np.log(np.finfo("f").eps), places=5)

    def test_read_only_input(self):
        v = np.cos(np.arange(5700) * 0.11).astype("f")
        copy = v.copy()
        v.flags.writeable = False
        transducer.features(v)
        np.testing.assert_array_equal(v, copy)


class Agreement(unittest.TestCase):
    def transcribe(self, rows, readings, **kw):
        return g.reconcile(
            rows, readings, 0.0, 10.0, activity(), lambda *x: 1.0, live.japanese_clean, **kw
        )[0]

    def fill(self, a, b, turn=False):
        readings = []
        for model, text in (("sense", a), ("reazon", b)):
            stream = [(.6 + .13 * i, c, .97) for i, c in enumerate(text)]
            readings.extend(g.parts(model, stream, 0, 5))
        data = activity(5)
        if turn:
            data.values[130:, 3] = .95
            data.values[130:, 2] = 0
        return g.reconcile([], readings, 0, 5, data, lambda *x: 1, live.japanese_clean)

    def test_gap_restores_numbers_without_losing_separate_token_punctuation(self):
        for text, opposite in [
            ("今の時刻は12:30です", "今の時刻は1230です"),
            ("温度は-5度だ", "温度は5度だ"),
            ("数字は1.5です", "数字は15です"),
            ("値段は1,500円です", "値段は1円です"),
        ]:
            with self.subTest(text=text):
                self.assertEqual([r[2] for r in self.fill(text, text)[0]], [text])
                self.assertFalse(self.fill(text, opposite)[0])
                self.assertFalse(self.fill(opposite, text)[0])
        points = g.tokens("sense", [(1, "-", .87), (1.15, "6", .96), (1.4, "度", 1)], 0, 3)
        self.assertEqual([(u.t, u.text) for u in points], [(1.15, "-6"), (1.4, "度")])
        self.assertEqual(points[0].p, .87)

    def test_gap_restoration_respects_corroborated_turns(self):
        words = "大丈夫ですかはい"
        self.assertEqual(self.fill(words, words)[0], [[.37, 1.77, words]])
        lines, events = self.fill(words, words, True)
        self.assertEqual(lines, [[.37, 1.3, "大丈夫ですか"], [1.3, 1.77, "はい"]])
        self.assertEqual({k for k, a, b in events}, {"fill", "turn"})
        self.assertEqual(self.fill("明日から勉強します", "明日から勉強します", True)[0][0][2],
                         "明日から勉強します")

    def test_loop_replacement_uses_same_turn_boundary(self):
        text = "大丈夫ですかはい"
        with patch.object(g, "replacement_after_loop", return_value=[[.37, 1.77, text]]):
            lines, events = self.fill(text, text, True)
        self.assertEqual(lines, [[.37, 1.3, "大丈夫ですか"], [1.3, 1.77, "はい"]])
        self.assertEqual({k for k, a, b in events}, {"loop", "turn"})

    def test_followup_stages_preserve_numeric_tokens_and_newly_separated_answers(self):
        from concurrent.futures import Future

        for adaptive in (False, True):
            for text in ("温度は-5度だ", "数字は1.5です", "今の時刻は12:30です", "大丈夫ですかはい"):
                with self.subTest(adaptive=adaptive, words=text):
                    data = activity(5)
                    expect = [text]
                    if "ですか" in text:
                        data.values[130:, 3] = .95
                        data.values[130:, 2] = 0
                        expect = ["大丈夫ですか", "はい"]
                    stream = [(.6 + .13*i, c, .97) for i, c in enumerate(text)]
                    view = evidence.View(data, 0, 5, np.ones(157, "f"), [])
                    view.add("reazon", stream, 0, 5)
                    task = Future()
                    task.set_result(view)
                    pipe = evidence.Pipeline(Path("missing"), adaptive=adaptive)
                    pipe.independent = Mock()
                    pipe.independent.decode.return_value = []
                    sense = Mock()
                    sense.decode.return_value = ([], [])
                    words, marks = pipe.finish(
                        task, np.zeros(80000, "f"), 0, 0, 5, [], sense,
                        [stream, ["<|ja|>", "<|Speech|>"], 0, 5],
                        lambda: None, live.japanese_clean,
                    )
                    self.assertEqual([line for a, b, line in words], expect)
                    self.assertIn("fill", {m[0] for m in marks})
                    if len(expect) == 2:
                        self.assertIn(("change", 1.3, 1.3), marks)
                        self.assertIn(("turn", .37, 1.77), marks)

    def test_two_offsets_are_one_vote(self):
        a = reading("sense", "行きましょう")
        self.assertFalse(self.transcribe([], [a, replace(a, window=0.5)]))

    def test_phone_units_are_not_timestamps_in_padding(self):
        self.assertFalse(g.tokens("reazon", [(-0.9, "猫", 1.0), (4.7, "だ", 1.0)], 0, 4))
        p = g.tokens(
            "reazon", [(-0.9, "明", 0.8), (1.4, "日", 0.9), (1.7, "で", 0.95), (4.8, "す", 0.6)], 0, 4
        )
        self.assertTrue(1.0 < p[0].t < p[1].t < p[2].t < p[-1].t < 2.1)
        self.assertFalse(p[0].anchored or p[-1].anchored)

    def test_time_beats_text_only_repetition(self):
        a = reading("sense", "父母父母", t=0.5, step=0.31)
        b = reading("reazon", "父母", t=1.10, step=0.31)
        selected = g.aligned(a, b)
        self.assertAlmostEqual(selected.left.t0, 1.12, places=2)
        self.assertEqual(selected.hits, 2)

    def test_misaligned_repetition(self):
        a = reading("sense", "明日来ます")
        b = reading("reazon", "明日来ます", t=3.0)
        self.assertFalse(self.transcribe([], [a, b]))

    def test_only_observed_words_within_time(self):
        readers = [reading("sense", "大丈夫", 1.55), reading("reazon", "大丈夫", 1.60)]
        self.assertEqual(self.transcribe([], readers), [[1.32, 2.05, "大丈夫"]])
        self.assertEqual(self.transcribe([], readers[::-1]), [[1.32, 2.05, "大丈夫"]])
        self.assertFalse(self.transcribe([], readers, allow=lambda row: False))
        for threshold in [0.0, 0.034, 0.095]:
            out, _ = g.reconcile(
                [], readers, 0.0, 10.0, activity(), lambda *args: threshold, live.japanese_clean
            )
            self.assertFalse(out)

    def test_recovery_cannot_move_existing_words(self):
        original = [[0.55, 1.9, "切符は？"], [2.05, 2.8, "大丈夫"]]
        readers = [reading("sense", "大丈夫", 1.55), reading("reazon", "大丈夫", 1.60)]
        self.assertEqual(self.transcribe(original, readers), original)

    def test_credits_and_repeated_noise_never_create_speech(self):
        for text in ("ご視聴ありがとうございました", "ああああ", "はいはいはい", "ん", "ほら", "です"):
            self.assertFalse(self.transcribe([], [reading(k, text) for k in ["sense", "reazon"]]))

    def test_same_utterance_is_not_split_between_people_without_evidence(self):
        row = [0, 1.8, "大丈夫？はい"]
        r = reading("sense", "大丈夫はい", 0.25, step=0.26)
        self.assertEqual(g.cut_dialogue(row, [0.93], [r]), [[0, 0.93, "大丈夫？"], [0.93, 1.8, "はい"]])
        self.assertEqual(g.cut_dialogue(row, [], [r]), [row])
        self.assertEqual(
            g.cut_dialogue(row, [0.93], [replace(r, units=tuple(replace(u, p=0.28) for u in r.units))]),
            [row],
        )
        self.assertEqual(g.cut_dialogue(row, [0.93], [replace(r, engine="reazon")]), [row])

    def test_no_changes_to_protected_information(self):
        for src, alt in [
            ("今行かない", "今行きたい"),
            ("私が歩いた", "僕が歩いた"),
            ("10人来た", "11人来た"),
        ]:
            original = [[0.20, 2.0, src]]
            readings = [reading(k, alt, 0.45) for k in ("sense", "reazon")]
            self.assertEqual(self.transcribe(original, readings), original)

    def test_protect_repeated_replies(self):
        r = [[i, i + 0.65, "本当？"] for i in range(4)]
        r += [[5, 5.25, "あ"], [5.35, 5.6, "あ"], [5.8, 6.0, "あ"]]
        a = [reading("sense", "本当", i + 0.20) for i in range(4)]
        self.assertEqual(g.remove_echoes(r, a), r[:4])
        self.assertEqual(g.remove_echoes([[0, 0.5, "あ？"]], []), [[0, 0.5, "あ？"]])

    def test_bad_clip_times_rejected(self):
        self.assertFalse(g.tokens("reazon", [(2, "a", 1), (1, "b", 1)], 0, 3))
        self.assertFalse(g.tokens("sense", [(1, "猫", float("nan"))], 0, 3))
        self.assertFalse(g.tokens("sense", [(float("nan"), "猫", 1)], 0, 3))


class Pipeline(unittest.TestCase):
    def test_cancel_prevents_weights_or_decode(self):
        with TemporaryDirectory() as home:
            p = evidence.Pipeline(Path(home), 1)
            try:
                interrupt = Mock(side_effect=live.Jumped)
                task = p.launch(np.ones(16000, "f"), 0, 0, 1.0, interrupt)
                with self.assertRaises(live.Jumped):
                    task.result(timeout=10)
                self.assertIsNone(p.independent)
            finally:
                p.close()

    def test_silent_or_short_data_requires_no_model(self):
        p = evidence.Pipeline(Path("missing"), 0)
        try:
            for v in (np.zeros(16000, "f"), np.zeros(0, "f"), np.ones(312, "f")):
                self.assertIsNone(p._observe(v, 3, 3, 4, lambda: None))
        finally:
            p.close()

    def test_context_boundary_blocks_merge_only(self):
        a = [[0, 1.25, "間に合いません"], [1.38, 1.81, "でした。"]]
        self.assertEqual(len(evidence.clauses(a, [], contextual.sakura_clauses)), 1)
        for e in [("overlap", 1.0, 1.45), ("change", 1.33, 1.33)]:
            self.assertEqual(evidence.clauses(a, [e], contextual.sakura_clauses), a)
        self.assertEqual(evidence.clauses([], [], contextual.sakura_clauses), [])

    def test_cached_observations_are_not_text(self):
        with TemporaryDirectory() as temp:
            f = Path(temp) / "0.asr"
            source = [[[0.3, 1.0, "今日は"]], "", "", "ja", [0, 5], live.RECALL]
            events = [["change", 1.4, 1.4]]
            f.write_text(json.dumps(source + [[], events]), encoding="utf-8")
            self.assertEqual(live.speech_record(f, 5)[7], events)
            for bad in (
                [[1.0, 2.0, "text"]],
                [["overlap", -1.0, 2.0]],
                [[None, 1, 2]],
                ["x"],
                None,
                False,
                events * 257,
            ):
                f.write_text(json.dumps(source + [[], bad]), encoding="utf-8")
                self.assertEqual(live.speech_record(f, 5), source)

    def test_pinned_weights_and_offline_validation(self):
        expected = {name for name, _, _, _ in lab_models.FILES}
        self.assertEqual(len(expected), len(lab_models.FILES))
        for name, source, size, sha in lab_models.FILES:
            self.assertNotIn("..", Path(name).parts)
            self.assertRegex(source, r"^[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]+/resolve/[0-9a-f]{40}/")
            self.assertGreater(size, 0)
            self.assertRegex(sha, "^[a-f0-9]{64}$")
        with TemporaryDirectory() as home, patch("download.fetch") as fetch:
            with self.assertRaises(ValueError):
                lab_models.verify(Path(home))
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
