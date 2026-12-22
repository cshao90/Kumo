"""Deterministic source, review and cache tests. Uses no model weights."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

import av

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import live
import timed_jp as jp


class StopIdle(Exception):
    pass


class Controller:
    def __init__(self):
        self.translations = []
        self.reviews = []
        self.raw = False

    def translate(self, lines, *args, **kw):
        self.translations.extend(lines)
        return [(live.RAW + s if self.raw else "译文" + s[-1]) for s in lines]

    def proofread(self, block, *rest):
        self.reviews.extend(row[2] for row in block)
        return ["核对" + row[2][-1] for row in block], "reviewed"


class Resume(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.video = self.root / "音声.wav"
        self.status = self.root / "state.json"
        self.side = self.video.with_suffix(".ja.srt")
        self.output = self.root / "lab"
        self.clock = self.status.with_suffix(".pos")
        self.timeline(46, [(1, 4), (19, 22), (34, 39), (40, 44)])
        self.mt = Controller()
        self.events = []
        stack.enter_context(patch.object(live, "check"))
        stack.enter_context(patch.object(live, "load_models", side_effect=AssertionError("Unexpected ASR")))
        stack.enter_context(patch.object(live, "Translator", return_value=self.mt))
        stack.enter_context(patch.object(live.Performance, "bind"))
        stack.enter_context(patch.object(live, "write_state", self.capture))

    def timeline(self, duration, times):
        with wave.open(str(self.video), "wb") as f:
            f.setparams((1, 1, 8000, 0, "NONE", ""))
            f.writeframes(b"\x80" * (8000 * duration))
        self.script = [(a, b, "確認します" + str(n)) for n, (a, b) in enumerate(times)]
        self.side.write_text(live.srt(self.script, 2), "utf-8")

    def capture(self, path, message, **state):
        self.events.append((message, json.loads(json.dumps(state))))
        if len(self.events) > 100:
            raise AssertionError("Subtitle loop")
        if message == "当前片段已就绪，正在等待播放":
            raise StopIdle()

    def run_case(
        self, clock="0 1 46 0 1", engine="sakura", review="off", policy="flow", target="zh", idle=False
    ):
        self.events.clear()
        self.clock.write_text(clock, "ascii")
        try:
            live.play(
                self.video,
                0,
                self.status,
                "ja",
                self.root / "base",
                "duo",
                target,
                "fast",
                "cpu",
                engine,
                "natural",
                review,
                policy,
                lab_root=self.output,
                adaptive=True,
                prefer_jp_text=True,
                require_jp_text=True,
            )
        except StopIdle:
            if not idle:
                raise
        last = self.events[-1][1]
        self.assertFalse(last.get("error"))
        self.assertEqual(last["jp_text"], "external")
        self.assertEqual(bool(last.get("done")), not idle)
        return last

    def test_limited_lookahead_reviews_both_sides_of_a_carry(self):
        for model in ("hy", "sakura"):
            with self.subTest(model):
                self.mt.reviews.clear()
                result = self.run_case("37 0 46.08 0 1 30", model, "on", "quality", idle=True)
                self.assertIn(self.script[2][2], self.mt.reviews)
                self.assertIn(self.script[3][2], self.mt.reviews)
                self.assertEqual(result["subtitle_duration"], 46)
                self.assertEqual(result["review_total"], result["review_done"])
                self.assertTrue(any(a <= 37 < b for a, b in result["reviewed_ranges"]))
                for _, progress in self.events:
                    if any(a <= 37 < b for a, b in progress.get("reviewed_ranges", [])):
                        self.assertIn([34, 39, "核对2"], progress["rows"])

    def test_whole_video_review_drains_after_player_runs_past_the_demuxer(self):
        finished = self.run_case("46.02 1 46.08 0 1 30", review="on")
        self.assertEqual(finished["review_done"], 3)
        self.assertEqual(finished["review_done"], finished["review_total"])
        self.assertTrue(all(s.startswith("核对") for a, b, s in finished["rows"]))

    def test_first_available_message_has_both_simultaneous_cues(self):
        self.timeline(10, [(0.25, 1), (2, 7), (2, 5), (8, 9)])
        for model in ("sakura", "hy"):
            with self.subTest(model):
                self.run_case("2.5 1 10 0 1", model)
                shown = next(d for _, d in self.events if d.get("rows"))
                self.assertEqual(
                    [v for v in shown["rows"] if v[0] <= 2.5 < v[1]], [[2, 7, "译文1"], [2, 5, "译文2"]]
                )

    def test_seek_into_warm_slot_does_not_cover_a_missing_parent(self):
        self.timeline(36, [(0.25, 1), (16, 22), (18, 23), (26, 34)])
        self.run_case("24 0 36 0 1", idle=True)
        self.run_case("19 1 36 0 1")
        checked = 0
        for _, state in self.events:
            if any(x <= 19 < y for x, y in state.get("ranges", [])):
                checked += 1
                self.assertEqual([s for a, b, s in state["rows"] if a <= 19 < b], ["译文1", "译文2"])
        self.assertGreater(checked, 0)

    def test_duration_falls_back_to_player_during_track_discovery(self):
        original = av.open

        class Missing:
            duration = None

            def __enter__(other):
                other.container = original(str(self.video))
                other.streams = other.container.streams
                return other

            def __exit__(other, *exc):
                other.container.close()

        with patch.object(av, "open", side_effect=lambda *a, **k: Missing()):
            state = self.run_case(target="original")
        self.assertEqual(state["subtitle_duration"], 46)
        self.assertEqual(len(state["rows"]), len(self.script))

    def test_old_cache_used_for_replay_is_not_expired_or_recreated(self):
        result = self.run_case()
        cache = self.output / "Subtitles" / ".cache"
        speech = cache / ("speech-" + result["listen_key"])
        translations = cache / Path(result["file"]).name.split(".")[1]
        old = int(time.time()) - 40 * 86400
        for d in (speech, translations):
            os.utime(d, (old, old))
        self.assertEqual(self.run_case()["rows"], result["rows"])
        for d in (speech, translations):
            self.assertGreater(d.stat().st_mtime, time.time() - 60)
        speech.rmdir()
        self.run_case()
        self.assertFalse(speech.exists())

    def test_edited_file_is_read_or_left_intact(self):
        result = self.run_case()
        path = Path(result["file"])
        fixed = path.read_text("utf-8").replace("译文1", "手工修改")
        utf16 = fixed.encode("utf-16")
        path.write_bytes(utf16)
        self.assertEqual(self.run_case()["rows"][1][2], "手工修改")
        self.assertEqual(path.read_bytes(), utf16)
        manual = fixed.replace("00:00:04,000", "00:00:04,000 X1:10 X2:20 Y1:1 Y2:20")
        path.write_text(manual, "utf-8")
        changed = self.run_case()
        self.assertFalse(changed["file"])
        self.assertEqual(path.read_text("utf-8"), manual)
        self.assertEqual(changed["rows"], result["rows"])

    def test_automatic_untranslated_export_can_be_retried(self):
        self.mt.raw = True
        pending = self.run_case()
        path = Path(pending["file"])
        self.assertIn(live.RAW, path.read_text("utf-8"))
        self.assertEqual(live.saved_rows(path), [])
        self.mt.raw = False
        done = self.run_case()
        self.assertEqual(done["file"], str(path))
        self.assertNotIn(live.RAW, path.read_text("utf-8"))
        self.assertEqual(live.saved_rows(path), done["rows"])

    def test_edited_fallback_with_unchanged_mtime_is_preserved(self):
        self.mt.raw = True
        path = Path(self.run_case()["file"])
        stamp = path.stat().st_mtime_ns
        edited = path.read_text("utf-8").replace("確認します0", "手工修改")
        path.write_text(edited, "utf-8")
        os.utime(path, ns=(stamp, stamp))
        self.mt.raw = False
        self.assertFalse(self.run_case()["file"])
        self.assertEqual(path.read_text("utf-8"), edited)


class TrackBounds(unittest.TestCase):
    def test_long_partial_track_cannot_replace_the_last_forty_minutes(self):
        full = [(i, i + 4, "もう出ます") for i in range(0, 7200, 6)]
        for kind in ("embedded", "external"):
            with self.assertRaises(jp.Unusable):
                jp.accept(kind, full[:800], 7200)
            self.assertEqual(len(jp.accept(kind, full[:-90], 7200).rows), 1110)

    def test_two_windows_and_pending_review(self):
        parts = jp.Intervals([(17, 40, "まだ帰れない")], 18, 3, 45, "R")
        self.assertEqual(parts.coverage([[36, 45]], {2}), [[40, 45]])
        self.assertEqual(parts.coverage([[36, 45]], {0, 2}, {0}), [[40, 45]])
        self.assertEqual(parts.coverage([[36, 45]], {0, 2}), [[36, 45]])
        self.assertEqual(parts.needed(39, 2, {0, 2}, {0}), 0)
        self.assertEqual(parts.needed(40, 2, {0, 2}, {0}), 2)
