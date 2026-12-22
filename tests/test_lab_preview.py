"""Exercise the real audio pump, clock, publication and cache without ASR weights."""

import json, sys, unittest, threading
from contextlib import ExitStack, nullcontext
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch, Mock
import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import acoustic, agreement as g, evidence, live, routing


def make_view(text="風が強いね"):
    data = np.zeros((600, 5), "f")
    data[:, 0] = data[:, 2] = 0.95
    r = g.Reading("reazon", 0.0, tuple(g.Point(0.6 + i * 0.17, c, 0.96) for i, c in enumerate(text)))
    return evidence.View(acoustic.SpeechMap(0.0, 6.0, 0.01, data), 0.0, 6.0, np.ones(190), [r])


class Preview(unittest.TestCase):
    def test_second_independent_reading(self):
        expected = [[0.45, 1.65, "風が強いね"]]
        v = make_view()
        first = evidence.prompt_preview(expected, v, 0.15, live.japanese_clean)
        self.assertIsInstance(first, evidence.FirstCue)
        self.assertEqual(first[0], expected)
        self.assertIsNot(first[0][0], expected[0])
        self.assertFalse(evidence.prompt_preview(expected, v, 1.61, live.japanese_clean))
        self.assertFalse(
            evidence.prompt_preview(expected, make_view("雨が強いね"), 0.15, live.japanese_clean)
        )
        v.activity.values[:, 1] = 0.6
        self.assertFalse(evidence.prompt_preview(expected, v, 0.15, live.japanese_clean))

    def test_previews_only_on_request_and_never_displace_a_seek_suffix(self):
        p = live.SpeechPump(None, (0.0, True, 18, 3), 1, 1, set(), None, Obj(asr_workers=1))
        self.assertFalse(p.offer_current(0, 3, "obsolete"))
        p.request = (0, 3)
        self.assertFalse(p.offer_current(0, 2, "old epoch"))
        self.assertTrue(p.offer_current(0, 3, "early"))
        p.offer(0, 3, "suffix")
        self.assertFalse(p.offer_current(0, 3, "late"))
        self.assertEqual(p.preview, (0, 3, "suffix"))

    def play(self, *, paused=False, jump=False, policy="flow", reject=False, adaptive=False, force_cache=False):
        with TemporaryDirectory() as tmp, ExitStack() as st:
            base = Path(tmp)
            media = base / "film.wav"
            media.touch()
            state = base / "result.json"
            pos = state.with_suffix(".pos")
            live.atomic(pos, "0.1 1 6 0 " + str(int(paused)))
            ctx = Obj(duration=6 * av.time_base, streams=Obj(audio=[0]))
            rows = [[0.45, 1.65, "風が強いね"], [2.0, 3.6, "傘を持ってきた"]]
            view = make_view("雨が強いね" if reject else "風が強いね")
            profile = evidence.Pipeline
            declared = threading.Event()
            read_requested = threading.Event()
            durable = threading.Event()
            original_atomic = live.atomic

            def record(path, *args, **kwargs):
                original_atomic(path, *args, **kwargs)
                if path.suffix == ".asr":
                    durable.set()

            if force_cache:
                st.enter_context(patch.object(live, "atomic", record))
            old_read = live.SpeechPump.read
            old_offer = live.SpeechPump.offer_current
            outputs = []
            offers = []
            calls = []

            def requested(p, n, *args):
                read_requested.set()
                return old_read(p, n, *args)

            def offer(p, n, epoch, item):
                with p.cv:
                    p.cv.wait_for(lambda: (n, epoch) in (p.request, p.previewed), timeout=5.0)
                result = old_offer(p, n, epoch, item)
                offers.append(result)
                return result

            def screen(data, origin, lo, hi, check, listen, clean):
                self.assertTrue(read_requested.wait(5.0))
                first = "風は強いね"
                obs = [
                    [(0.6 + i * 0.17, c, 0.96) for i, c in enumerate(first)],
                    ["<|ja|>", "<|Speech|>"],
                    0.0,
                    6.0,
                ]
                phrase = routing.Phrase([0.46, 1.65, first], len(first), len(first), True, True)
                return view, obs, routing.Screening((phrase,), "uncovered")

            def finish(
                p, fut, data, origin, lo, hi, original, sv, first, check, clean, source, level, edges, early
            ):
                check()
                if fut:
                    fut.result(timeout=5.0)
                self.assertTrue(read_requested.wait(5.0))
                early(view)
                if not (paused or reject or policy == "quality"):
                    self.assertTrue(declared.wait(10.0), "First cue did not precede final verification")
                check()
                return rows, [("reread", 2.0, 3.6), ("change", 1.7, 1.7)]

            def publish(p, msg, **kw):
                if "rows" not in kw:
                    return
                outputs.append(dict(json.loads(json.dumps(kw)), label=msg))
                if not kw["done"] and kw["rows"]:
                    declared.set()
                    if force_cache:
                        self.assertTrue(durable.wait(5.0))

            def mt(lines, *args):
                calls.append(lines[:])
                if jump and len(calls) == 1:
                    live.atomic(pos, "0.3 1 6 1 0")
                    declared.set()
                    return ["obsolete"]
                return [
                    {"風が強いね": "风真大啊", "風は強いね": "预览译文", "傘を持ってきた": "带伞了"}[x]
                    for x in lines
                ]

            trans = Mock()
            trans.translate.side_effect = mt
            sense = Mock()
            sense.recover.return_value = rows
            pcm = np.full(6 * 16000, 0.03, "f")
            st.enter_context(patch.object(av, "open", return_value=nullcontext(ctx)))
            for name, value in dict(
                read_slot=(pcm, 0.0, 0.0, 6.0),
                low_memory=False,
                load_models=(Obj(model=Obj(num_workers=1)), trans),
                speech_gaps=[],
                japanese_gaps=[],
                post_pause_dialogue=None,
                decode_speech=([], Obj(language="ja", duration_after_vad=1.0)),
                allocation=(8, 8, True),
                seek_split=None,
                SenseVoiceSmall=sense,
            ).items():
                st.enter_context(patch.object(live, name, return_value=value))
            st.enter_context(
                patch.object(
                    live,
                    "phrases",
                    side_effect=lambda seg, origin, lo, hi, *rest: rows if (lo, hi) == (0.0, 6.0) else [],
                )
            )
            st.enter_context(patch.object(live, "clean_rows", side_effect=lambda lines, *a, **k: lines))
            st.enter_context(patch.object(live, "write_state", side_effect=publish))
            st.enter_context(patch.object(live.Performance, "bind"))
            st.enter_context(patch.object(live.SpeechPump, "read", requested))
            st.enter_context(patch.object(live.SpeechPump, "offer_current", offer))
            st.enter_context(patch.object(profile, "_observe", return_value=view))
            st.enter_context(patch.object(profile, "finish", finish))
            st.enter_context(patch.object(profile, "screen", side_effect=screen))
            live.play(
                media,
                0,
                state,
                "ja",
                base,
                "duo",
                "zh",
                "fast",
                "cpu",
                review="off",
                policy=policy,
                lab_root=base / "sandbox",
                adaptive=adaptive,
            )
            trans.dispose.assert_called_once_with()
            self.assertTrue(outputs[-1]["done"])
            correct = [[0.45, 1.65, "风真大啊"], [2.0, 3.6, "带伞了"]]
            self.assertEqual(outputs[-1]["rows"], correct)
            exported = Path(outputs[-1]["file"])
            self.assertTrue(exported.is_relative_to(base / "sandbox"))
            self.assertEqual(live.saved_rows(exported), correct)
            self.assertFalse((base / "Subtitles").exists())
            self.assertFalse(any("obsolete" in str(x["rows"]) for x in outputs))
            self.assertEqual(len(list(base.rglob("*.asr"))), 1)
            record = json.loads(next(base.rglob("*.asr")).read_text(encoding="utf-8"))
            self.assertEqual(record[0], rows)
            self.assertEqual(outputs[-1]["listen"], [[2.0, 3.6, 4]])
            with patch.object(live, "load_speech", side_effect=AssertionError("cached playback reloaded")):
                live.play(
                    media,
                    0,
                    state,
                    "ja",
                    base,
                    "duo",
                    "zh",
                    "fast",
                    "cpu",
                    review="off",
                    policy=policy,
                    lab_root=base / "sandbox",
                    adaptive=adaptive,
                )
            self.assertEqual(outputs[-1]["listen"], [[2.0, 3.6, 4]])
            self.assertEqual(outputs[-1]["rows"], correct)
            trans.dispose.assert_called_once_with()
            return outputs, offers, calls

    def test_only_confirmed_current_line_published_early(self):
        out, offers, calls = self.play()
        self.assertEqual(offers, [True])
        early = next(x for x in out if x["rows"])
        self.assertFalse(early["done"])
        self.assertEqual(early["rows"], [[0.45, 1.65, "风真大啊"]])
        self.assertEqual(early["ranges"], [[0.45, 1.65]])
        self.assertEqual(early["progress"], 0)
        self.assertEqual(early["label"], "临时字幕 · 正在复听")
        self.assertTrue(all(x["label"] == early["label"] for x in out if x["rows"] == early["rows"] and x["progress"] == 0))
        self.assertFalse(any("临时字幕" in x["label"] for x in out if x["done"]))
        self.assertEqual(calls[0], ["風が強いね"])

    def test_cache_committed_while_first_line_is_still_visible(self):
        # Force the worker to finish its ASR write before the next UI update.
        # Until we have translated its final rows, the visible line is a draft.
        for adaptive in (False, True):
            with self.subTest(adaptive=adaptive):
                reports, _, _ = self.play(force_cache=True, adaptive=adaptive)
                labels = [x["label"] for x in reports if x["progress"] == 0 and len(x["rows"]) == 1]
                self.assertGreaterEqual(len(labels), 2)
                self.assertEqual(set(labels), {"临时字幕 · 正在复听"})

    def test_seek_discards_temporary_result(self):
        self.assertEqual(self.play(jump=True)[1], [True])

    def test_quick_reading_is_not_an_export_or_translation_context(self):
        out, offers, calls = self.play(adaptive=True)
        self.assertEqual(sum(offers), 1)
        self.assertEqual(calls[0], ["風は強いね"])
        self.assertEqual(calls.count(["風は強いね"]), 1)
        self.assertEqual(next(x["rows"] for x in out if x["rows"]), [[0.46, 1.65, "预览译文"]])
        self.assertNotIn("预览译文", str(out[-1]["rows"]))

    def test_quick_reading_avoids_double_work_after_seek(self):
        out, offers, calls = self.play(adaptive=True, jump=True)
        self.assertEqual(sum(offers), 1)
        self.assertEqual(calls.count(["風は強いね"]), 1)
        self.assertFalse(any("预览译文" in str(x["rows"]) for x in out))

    def test_quick_reading_suppressed_during_pause_or_quality(self):
        for options in [dict(paused=True), dict(policy="quality")]:
            with self.subTest(options):
                out, offers, calls = self.play(adaptive=True, **options)
                self.assertFalse(offers)
                self.assertEqual(len(calls), 1)

    def test_no_duplicate_work_on_pause_or_in_quality_policy(self):
        for options in [dict(paused=True), dict(policy="quality"), dict(reject=True)]:
            with self.subTest(options):
                out, offers, calls = self.play(**options)
                self.assertFalse(offers)
                self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
