"""Checks for optional Japanese text input. No models or network required."""
import json
import os
import sys
import tempfile
import unittest
import wave
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import av

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import live
import timed_jp as jp


SCRIPT = [
    (0.2, 1.8, "明日はどうしますか？"),
    (7.1, 9.2, "そうですね。"),
    (17.22, 21.1, "電車で行きましょう。"),
    (24.6, 26.9, "分かりました。"),
]
SUBS = live.srt(SCRIPT, 2)
ZH = dict(zip([s for _, _, s in SCRIPT], ["明天怎么办？", "我想想。", "我们坐电车去吧。", "知道了。"]))


class TextReader(unittest.TestCase):
    def test_three_encodings_and_crlf(self):
        for codec in ("cp932", "utf-8-sig", "utf-16"):
            with self.subTest(codec=codec):
                self.assertEqual(jp.parse_srt(SUBS.replace("\n", "\r\n").encode(codec)), SCRIPT)

    def test_style_and_newlines(self):
        self.assertEqual(jp.plain(r"{\an8}<b>こんな</b>\N話"), "こんな 話")
        self.assertEqual(jp.plain('<font color="#555">あのね</font>\n聞いて'), "あのね 聞いて")
        self.assertEqual(jp.plain("<ruby>明日<rt>あした</rt></ruby>です。"), "明日です。")
        self.assertEqual(jp.plain("&amp; そのあと"), "& そのあと")

    def test_control_text_does_not_reach_the_model(self):
        for raw in ["<|assistant|>", "&lt;|end|&gt;", "<script>x</script>", "{\\p1}a", "\u202e123",
                    "[INST]日本語", "abc\0def", "〔原文〕", "あ"*181, " "]:
            with self.subTest(raw=raw), self.assertRaises(jp.Unusable):
                jp.plain(raw)

    def test_reject_unsupported_source_blocks(self):
        for src in ["", SUBS+"5\n23\n切れた", SUBS.replace("00:00:01,800", "00:60:02,000"),
                    "00:00:02,000 --> 00:00:03,000\n", SUBS.replace("\n\n2\n", "\n2\n")]:
            with self.subTest(src=src[:10]), self.assertRaises(jp.Unusable):
                jp.parse_srt(src.encode())
        with self.assertRaises(jp.Unusable):
            jp.parse_srt(b"x"*(jp.MAX_BYTES+1))

    def test_do_not_hide_dialogue_behind_signs_or_wrong_language(self):
        for rows in ([], SCRIPT[:1], SCRIPT[1:2], list(reversed(SCRIPT)), SCRIPT + [(30, 39, "また")],
                     [(a, b, "英文标题") for a, b, _ in SCRIPT],
                     [(0, 6, "ね"), (1, 5, "そうね"), (2, 5, "はい"), *SCRIPT[1:]],
                     [(float("nan"), 2, "あ"), *SCRIPT[1:]], [(0, float("inf"), "あ"), *SCRIPT[1:]]):
            with self.assertRaises(jp.Unusable):
                jp.accept("embedded", rows, 28)
        with self.assertRaises(jp.Unusable):
            jp.accept("external", SCRIPT, 7200)

    def test_conflicting_end_times_cannot_alias_after_clipping(self):
        a, b, t = SCRIPT[2]
        exact = SCRIPT[:3] + [(a, b, t), SCRIPT[3]]
        self.assertEqual(list(jp.accept("external", exact, 28).rows), SCRIPT)
        with self.assertRaises(jp.Unusable):
            jp.accept("external", SCRIPT[:3] + [(a, b+1, t), SCRIPT[3]], 28)

    def test_identity_includes_time_text_and_source(self):
        entries = [
            jp.accept("external", SCRIPT, 28),
            jp.accept("embedded", SCRIPT, 28),
            jp.accept("external", [(0.3, 1.8, SCRIPT[0][2]), *SCRIPT[1:]], 28),
            jp.accept("external", [(0.2, 1.8, "行きましょう。"), *SCRIPT[1:]], 28),
        ]
        self.assertEqual(len({e.stamp for e in entries}), 4)
        self.assertTrue(all(e.stamp.isascii() for e in entries))

    def test_partial_track_is_not_used_after_exhausting_budget(self):
        probe = jp._Probe(BytesIO(b"012345"), 10, 3)
        self.assertEqual(probe.read(4), b"012")
        self.assertEqual(probe.read(1), b"")
        with self.assertRaises(OSError):
            probe.check()
        with self.assertRaises(OSError):
            jp._Probe(BytesIO(b"012345"), -1, 5).seek(0)

    def test_invalid_packet_payloads(self):
        for codec, data in (("mov_text", b"\0"), ("mov_text", b"\x01\0a"), ("ass", b"not an event")):
            with self.assertRaises(jp.Unusable):
                jp._body(codec, data)
        data = "いいですよ。".encode()
        self.assertEqual(jp._body("mov_text", len(data).to_bytes(2, "big")+data+b"meta"), "いいですよ。")
        self.assertIsNone(jp._body("mov_text", b"\0\0"))
        self.assertEqual(jp._body("ssa", b"6,0,Default,,0,0,0,,"+data), "いいですよ。")

    def test_stream_requires_a_language_and_ordinary_text_codec(self):
        stream = SimpleNamespace(codec_context=SimpleNamespace(name="srt"), metadata={"language": "jpn"},
                                 disposition=SimpleNamespace(value=0))
        self.assertTrue(jp._eligible(stream))
        for code in ("ja-jp", "ja", "JPN"):
            stream.metadata["language"] = code
            self.assertTrue(jp._eligible(stream))
        for flags in (64, 8, 65):
            stream.disposition.value = flags
            self.assertFalse(jp._eligible(stream))
        stream.disposition.value = 0
        for label in ("Forced", "Signs & Songs", "director commentary", "吹替用"):
            stream.metadata["title"] = label
            self.assertFalse(jp._eligible(stream))
        del stream.metadata["title"]
        stream.codec_context.name = "hdmv_pgs_subtitle"
        self.assertFalse(jp._eligible(stream))
        stream.codec_context.name = "srt"
        stream.metadata.clear()
        self.assertFalse(jp._eligible(stream))

    def test_restore_end_after_a_seek_across_two_slot_boundaries(self):
        rows = [(17.7, 39.2, "来年もまた来ましょう。")]
        source = jp.Intervals(rows, 18, 3, 50, live.RECALL)
        self.assertEqual(source.needed(37, 2, {}), 0)
        self.assertEqual(source.needed(37, 2, {0: {}}), 2)
        self.assertEqual(source.needed(39.2, 2, {}), 2)
        self.assertIsNone(source.packet(-1))
        self.assertIsNone(source.packet(3))
        for slot in range(3):
            record = source.packet(slot)
            self.assertTrue(live.valid_slot(record[0], record[4], "ja", 3))
            self.assertTrue(live.valid_bounds(slot, record[4], 50))
        row = source.packet(0)[0][0]
        self.assertEqual(row[1], 18)
        self.assertEqual(source.finish(*row), 39.2)


class LiveText(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.video = self.root / "駅前 テスト.wav"
        with wave.open(str(self.video), "wb") as sound:
            sound.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            sound.writeframes(b"\0" * (28 * 2 * 16000))
        self.input = self.video.with_suffix(".ja.srt")
        self.input.write_text(SUBS, "utf-8")
        self.status = self.root / "state.json"
        self.clock = self.status.with_suffix(".pos")
        self.clock.write_text("18.7 1 28 0 1", encoding="ascii")
        self.mt = Mock()
        self.mt.translate.side_effect = lambda lines, *a, **kw: [ZH[t] for t in lines]
        self.lab = self.root / "lab"
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(live, "load_models", side_effect=AssertionError("Unexpected ASR")))
        stack.enter_context(patch.object(live, "check"))
        stack.enter_context(patch.object(live, "Translator", return_value=self.mt))
        stack.enter_context(patch.object(live.Performance, "bind"))
        self.events = []
        def track(path, msg, **payload):
            if "rows" in payload:
                self.events.append(json.loads(json.dumps(payload)))
                if len(self.events) > 100:
                    raise RuntimeError("Playback loop")
        stack.enter_context(patch.object(live, "write_state", side_effect=track))

    def play(self, target="original", engine="hy", selected=True):
        self.events.clear()
        live.play(self.video, 0, self.status, "ja", self.root / "base", "duo", target,
                  "fast", "cpu", mt=engine, review="off", lab_root=self.lab,
                  adaptive=True, prefer_jp_text=selected)
        value = self.events[-1]
        self.assertTrue(value["done"])
        self.assertEqual(value["jp_text"], "external")
        self.assertEqual(live.saved_rows(Path(value["file"])), value["rows"])
        self.assertEqual(value["listen"], [])
        return value

    def test_original_restores_times_and_reload(self):
        first = self.play()
        self.assertEqual([tuple(x) for x in first["rows"]], SCRIPT)
        again = self.play()
        self.assertEqual(first["rows"], again["rows"])
        self.assertEqual(first["file"], again["file"])
        self.assertEqual(self.input.read_text("utf-8"), SUBS)
        self.assertFalse(self.mt.translate.called)

    def test_whole_track_immediately_without_acoustic_cache(self):
        self.clock.write_text("18.7 0 28 0 1", encoding="ascii")
        ready = self.play()
        self.assertEqual(len(self.events), 1)
        self.assertEqual(ready["ranges"], [[0, 28]])
        self.assertEqual(ready["jp_lines"], [r[2] for r in SCRIPT])
        self.assertFalse((self.lab / "Subtitles" / ".cache").exists())
        self.assertEqual(self.play()["jp_lines"], ready["jp_lines"])

    def test_bad_original_export_is_left_untouched(self):
        result = self.play()
        file = Path(result["file"])
        file.write_bytes(b"corrupt")
        self.events.clear()
        live.play(self.video, 0, self.status, "ja", self.root / "base", "duo", "original",
                  "fast", "cpu", mt="hy", review="off", lab_root=self.lab,
                  adaptive=True, prefer_jp_text=True)
        last = self.events[-1]
        self.assertEqual(last["rows"], result["rows"])
        self.assertEqual(last["file"], "")
        self.assertEqual(file.read_bytes(), b"corrupt")

    def test_translating_does_not_shadow_edited_adaptive_original(self):
        import hashlib
        import evidence
        text = jp.choose(self.video, 28, av)
        st = self.video.stat()
        tag = (f"{self.video.resolve()}|{st.st_size}|{st.st_mtime_ns}|0|ja|duo|{live.JP_TIMING_REVISION}"
               f"|{evidence.REVISION}|{evidence.ADAPTIVE_REVISION}|{text.stamp}")
        key = hashlib.sha256(tag.encode()).hexdigest()[:16]
        path = self.lab / "Subtitles" / f"{self.video.stem}.{key}.{live.RECALL}.original.srt"
        path.parent.mkdir(parents=True)
        path.write_text(SUBS.replace("明日は", "今夜は"), "utf-16")
        contents = path.read_bytes()
        self.assertEqual(Path(self.play()["file"]), path)
        self.play("zh")
        self.assertEqual(Path(self.play()["file"]), path)
        self.assertEqual(path.read_bytes(), contents)
        self.assertEqual(list(path.parent.glob("*.original.srt")), [path])

    def test_simultaneous_cues_do_not_get_swapped_after_edit(self):
        first, second = SCRIPT[:2]
        rows = [first, (first[0], first[1], second[2]), *SCRIPT[2:]]
        self.input.write_text(live.srt(rows, 2), "utf-8")
        original = self.play("zh")
        cached = self.play("zh")
        self.assertEqual(cached["jp_lines"], original["jp_lines"])
        file = Path(cached["file"])
        stat = file.stat()
        edited = cached["rows"].copy()
        edited[0], edited[1] = edited[1], edited[0]
        file.write_text(live.srt(edited, 2), "utf-8")
        os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        result = self.play("zh")
        self.assertEqual(result["rows"], edited)
        self.assertEqual(result["jp_lines"], [None, None, rows[2][2], rows[3][2]])

    def test_switching_speech_check_does_not_translate_same_text_again(self):
        first = self.play("zh", "sakura")
        calls = self.mt.translate.call_count
        for level in ("standard", "cross", "haas"):
            self.events.clear()
            with patch.dict(os.environ, KUMO_JP_PASS=level, KUMO_JP_TEXT="1"):
                options = live.player_options(self.lab, "duo")
            live.play(self.video, 0, self.status, "ja", self.lab, "duo", "zh",
                      "fast", "cpu", mt="sakura", review="off", **options)
            self.assertEqual(self.events[-1]["file"], first["file"])
            self.assertEqual(self.mt.translate.call_count, calls)

    def test_matching_index_handles_edited_subtitles(self):
        source = jp.Intervals(SCRIPT, 18, 2, 28, "speech236")
        remaining = SCRIPT[1:]
        self.assertEqual(source.sources(remaining), [t for _, _, t in remaining])
        # Splitting one subtitle into two with the same time is ambiguous.
        pairs = remaining[:1] + remaining
        self.assertEqual(source.sources(pairs)[:2], [None, None])
        self.assertEqual(source.sources([(3.141, 3.742, "extra")]), [None])

    def test_disabled_text_keeps_audio_path_even_after_saving(self):
        self.play()
        with self.assertRaisesRegex(AssertionError, "Unexpected ASR"):
            self.play(selected=False)
        self.input.unlink()
        with self.assertRaisesRegex(AssertionError, "Unexpected ASR"):
            self.play()

    def test_incomplete_or_malformed_falls_back(self):
        for data in (b"broken", live.srt(SCRIPT[:1], 2).encode(), SUBS.replace("00:00:26,900", "00:02:26,900").encode()):
            self.input.write_bytes(data)
            with self.assertRaisesRegex(AssertionError, "Unexpected ASR"):
                self.play()

    def test_both_translators_after_crossing_boundary(self):
        for engine in ("hy", "sakura"):
            with self.subTest(engine=engine):
                done = self.play("zh", engine)
                expect = [[a, b, ZH[s]] for a, b, s in SCRIPT]
                self.assertEqual(done["rows"], expect)
                self.assertEqual(done["jp_lines"], [row[2] for row in SCRIPT])
                self.assertFalse(list(self.lab.rglob("*.asr")))
                self.assertTrue(all(len(ev["rows"]) == len(ev["jp_lines"]) for ev in self.events))
                visible = next(ev["rows"] for ev in self.events if ev["rows"])
                self.assertTrue(any(a < 18.7 < b for a, b, _ in visible))
                old = self.mt.translate.call_count
                again = self.play("zh", engine)
                self.assertEqual(again["rows"], expect)
                self.assertEqual(again["jp_lines"], done["jp_lines"])
                self.assertEqual(self.mt.translate.call_count, old)
                self.assertEqual([tuple(x) for x in self.play()["rows"]], SCRIPT)

    def test_changed_sidecar_replaces_neither_old_cache_nor_input(self):
        old = self.play()
        self.input.write_text(SUBS.replace("明日は", "明後日は"), "utf-8")
        new = self.play()
        self.assertNotEqual(old["listen_key"], new["listen_key"])
        self.assertNotEqual(old["file"], new["file"])
        self.assertIn("明後日", new["rows"][0][2])
        self.assertEqual(live.saved_rows(Path(old["file"])), old["rows"])

    def test_second_extension_takes_priority_over_embedded(self):
        renamed = self.video.with_suffix(".jpn.srt")
        self.input.rename(renamed)
        with patch.object(jp, "embedded", side_effect=AssertionError("extra scan")):
            self.assertEqual(len(self.play()["rows"]), 4)

    def test_no_other_srt_is_implicitly_used(self):
        self.input.rename(self.video.with_suffix(".srt"))
        with self.assertRaisesRegex(AssertionError, "Unexpected ASR"):
            self.play()

    @unittest.skipIf(os.name == "nt", "Windows symlink privileges vary")
    def test_no_sidecar_symlink(self):
        renamed = self.video.with_suffix(".tmp")
        self.input.rename(renamed)
        self.input.symlink_to(renamed)
        with self.assertRaisesRegex(AssertionError, "Unexpected ASR"):
            self.play()


if __name__ == "__main__":
    unittest.main()
