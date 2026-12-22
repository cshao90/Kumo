"""An overlapping opening must not restart translation of the same speech."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import live


class OpeningGroup(unittest.TestCase):
    def render(self, engine, policy, spans, startup=0., *, jump=False, incomplete=False):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        movie = root / "title.wav"
        with wave.open(str(movie), "wb") as sink:
            sink.setparams((1, 1, 8000, 0, "NONE", ""))
            sink.writeframes(b"\x80" * 27 * 8000)
        text = [(x, y, f"これは第{i}行です。") for i, (x, y) in enumerate(spans)]
        movie.with_suffix(".ja.srt").write_text(live.srt(text, 2), "utf8")
        status = root / "job.json"
        status.with_suffix(".pos").write_text(f"{startup} 1 27 0 1 0", encoding="ascii")
        lookup = {s: f"翻译{i}" for i, (x, y, s) in enumerate(text)}
        expected = [[x, y, lookup[s]] for x, y, s in text]
        requests, notices = [], []

        class Local:
            def __init__(self, *a, **kw):
                pass

            def translate(self, lines, *args, **kwargs):
                requests.append(list(lines))
                if jump and len(requests) == 2:
                    status.with_suffix(".pos").write_text("19 1 27 1 1 0", "ascii")
                if incomplete and len(requests) == 1:
                    return [live.RAW + s for s in lines]
                return [lookup[s] for s in lines]

            def proofread(self, block, *args):
                return [r[3] for r in block], "reviewed"

        def capture(path, message, **state):
            if state.get("rows"):
                notices.append((len(requests), state))
                self.assertLess(len(notices), 100)
                for a, b, line in expected:
                    if any(a < stop and b > start for start, stop in state["ranges"]):
                        if incomplete and not state.get("done"):
                            self.assertTrue(any(x == a and y == b for x, y, _ in state["rows"]))
                        else:
                            self.assertIn([a, b, line], state["rows"])

        with ExitStack() as stack:
            stack.enter_context(patch.object(live, "Translator", Local))
            stack.enter_context(patch.object(live, "check"))
            stack.enter_context(patch.object(live, "load_speech", side_effect=AssertionError()))
            stack.enter_context(patch.object(live.Performance, "bind"))
            stack.enter_context(patch.object(live, "write_state", side_effect=capture))
            live.play(movie, 0, status, "ja", root / "base", "duo", "zh", "fast",
                      "cpu", engine, "natural", "on", policy, lab_root=root / "lab",
                      adaptive=True, prefer_jp_text=True, require_jp_text=True)
        final = notices[-1][1]
        self.assertTrue(final["done"])
        self.assertEqual(final["rows"], expected)
        self.assertEqual(final["jp_lines"], list(lookup))
        self.assertEqual(live.saved_rows(Path(final["file"])), expected)
        if startup == 0. and not jump:
            self.assertEqual([s for block in requests for s in block], list(lookup))
        return requests, notices

    def opening(self, spans, group):
        for engine in ("sakura", "hy"):
            for policy in ("quality", "flow"):
                with self.subTest(engine=engine, policy=policy):
                    calls, frames = self.render(engine, policy, spans)
                    self.assertEqual(frames[0][0], 1)
                    self.assertEqual(len(frames[0][1]["rows"]), group)
                    self.assertEqual(len(calls[0]), group)

    def test_third_inside_second(self):
        self.opening([(1, 2), (3, 9), (4, 5), (11, 13), (20, 26)], 3)

    def test_short_reply_inside_first(self):
        self.opening([(0, 11), (1, 1.5), (2, 3), (4, 6), (14, 15), (19, 23)], 4)

    def test_adjacent_turn_is_not_overlap(self):
        self.opening([(1, 2), (3, 5), (5, 6), (7, 11), (12, 22)], 2)

    def test_finish_after_the_boundary(self):
        self.opening([(1, 2), (3, 22), (6.1, 7), (18, 19), (23, 26)], 3)

    def test_seek_into_overlap(self):
        for engine in ("sakura", "hy"):
            calls, frames = self.render(engine, "quality", [(1, 2), (4, 23), (7, 8), (18, 20), (23, 26)], 19)
            self.assertTrue(frames[-1][1]["done"])

    def test_split_after_silence_matches_preview(self):
        spans = [(0, 4), (6, 10), (19, 20.5), (19.5, 20), (25, 26)]
        for engine in ("sakura", "hy"):
            for policy in ("quality", "flow"):
                calls, _ = self.render(engine, policy, spans, 19.)
                self.assertEqual(len(calls[0]), 2)
                self.assertEqual(calls.count(calls[0]), 1)
                self.assertEqual(sum(map(len, calls)), len(spans))
                retry, _ = self.render(engine, policy, spans, 19., incomplete=True)
                self.assertEqual(retry.count(retry[0]), 2)

    def test_seek_while_translating_second_group(self):
        spans = [(.1, .9), (1, 8), (2, 4), (4, 5), (9, 11), (12, 17),
                 (19, 20.5), (19.5, 20), (25, 26)]
        calls, _ = self.render("sakura", "quality", spans, jump=True)
        self.assertEqual(len(calls[0]), 4)
        self.assertEqual(calls.count(calls[0]), 1)
        # The second request was cancelled. It may not be reused.
        self.assertEqual(calls.count(calls[1]), 2)
        self.assertIn("第6行", calls[2][0])

    def test_matching_legacy_export_preserves_hand_edits(self):
        import hashlib
        from types import SimpleNamespace
        spans = [(1, 2), (3, 7), (4, 5), (11, 12), (24, 26)]
        for engine in ("sakura", "hy"):
            # Generate a completed file using the previous naming scheme.
            def old_hash(data):
                return hashlib.sha256(data.replace(b"|timed-head2|", b"|"))
            with patch.object(live, "hashlib", SimpleNamespace(sha256=old_hash)):
                _, notices = self.render(engine, "quality", spans)
            old = Path(notices[-1][1]["file"])
            edited = live.saved_rows(old)
            edited[0] = [1.15, 2.05, "手改的译文"]
            old.write_text(live.srt(edited, 2), "utf-16")
            data = old.read_bytes()
            lab = old.parents[1]
            root = lab.parent
            movie = root / "title.wav"
            status = root / "job.json"

            def replay():
                live.play(movie, 0, status, "ja", root / "base", "duo", "zh", "fast",
                          "cpu", engine, "natural", "on", "quality", lab_root=lab,
                          adaptive=True, prefer_jp_text=True, require_jp_text=True)
            with ExitStack() as stack:
                stack.enter_context(patch.object(live, "check"))
                stack.enter_context(patch.object(live.Performance, "bind"))
                stack.enter_context(patch.object(live, "load_speech", side_effect=AssertionError()))
                stack.enter_context(patch.object(live, "Translator", side_effect=AssertionError("unexpected MT")))
                import json
                replay()
                end = json.loads(status.read_bytes())
                self.assertEqual(Path(end["file"]), old)
                self.assertEqual(end["rows"], edited)
                self.assertIsNone(end["jp_lines"][0])
                sidecar = movie.with_suffix(".ja.srt")
                initial = sidecar.read_bytes()
                sidecar.write_bytes(initial.replace("第0".encode(), "第9".encode()))
                self.assertNotEqual(sidecar.read_bytes(), initial)
                with self.assertRaisesRegex(AssertionError, "unexpected MT"):
                    replay()
                sidecar.write_bytes(initial)
                old.write_text(live.srt([[1, 2, live.RAW + "それは"]], 2), "utf-8")
                with self.assertRaisesRegex(AssertionError, "unexpected MT"):
                    replay()
                old.write_bytes(data)
                # A file for the current key has priority over a legacy export.
                fresh_key = []
                def observe(data):
                    result = hashlib.sha256(data)
                    if b"|timed-head2|" in data:
                        fresh_key.append(result.hexdigest()[:16])
                    return result
                with patch.object(live, "hashlib", SimpleNamespace(sha256=observe)):
                    replay()
                current = old.with_name(f"title.{fresh_key[0]}.zh.srt")
                self.assertNotEqual(current, old)
                current.write_text(live.srt([[1, 2, "这版优先"]], 2), "utf-8")
                replay()
                self.assertEqual(json.loads(status.read_bytes())["rows"], [[1, 2, "这版优先"]])
                self.assertEqual(old.read_bytes(), data)

    def test_edited_separator_and_invalid_timing(self):
        rows = [[.25, 2, "一行\n第二行"], [3, 4, "往右 --> 走"], [4, 8, "回答"]]
        data = live.srt(rows, 2).strip()
        with TemporaryDirectory() as folder:
            video = Path(folder) / "edited.srt"
            for codec in ("utf-8-sig", "utf-16"):
                for separator in ("\n \t\n", "\n\n \n\t\n", "\n\u3000\n"):
                    content = data.replace("\n\n", separator).replace(" --> 00:", "-->00:")
                    video.write_bytes(content.replace("\n", "\r\n").encode(codec))
                    self.assertEqual(live.saved_rows(video), rows)
                for damaged in (data.replace("\n\n", "\n"),
                                data.replace("00:00:00,250", "9" * 350 + ":00:00,250"),
                                data.replace("00:00:03,000", "00:00:83,000"),
                                data.replace("00:00:04,000", "00:90:04,000")):
                    raw = damaged.encode(codec)
                    video.write_bytes(raw)
                    self.assertEqual(live.saved_rows(video), [])
                    self.assertEqual(video.read_bytes(), raw)
