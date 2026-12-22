"""Run the data path from a valid speech log through export and re-opening.

The WAV is blank and the translation is a test double. The clock, parser,
scheduler, cache, range publication and SRT reader are real.
"""

from contextlib import ExitStack
from pathlib import Path
import sys
import unittest
import wave
import json
from unittest.mock import patch, Mock
from tempfile import TemporaryDirectory

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / p) for p in ("pkg", "lab")]
import live, oracle, evidence


class RoundTrip(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.media = self.tmp / "clip.wav"
        with wave.open(str(self.media), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(16000 * 9 * 2))
        version = "|".join([live.JP_TIMING_REVISION, evidence.REVISION, evidence.ADAPTIVE_REVISION])
        self.media.with_suffix(".ref").write_text('[[0.7,1.5,"こんにちは"]]', "utf-8")
        self.work = self.tmp / "case"
        oracle.populate([self.media], self.work, (version, live.RECALL, live.SPAN, live.valid_slot))
        (self.audio_file,) = list(self.work.rglob("*.asr"))
        self.rows = [
            [0.1, 1.3, "花は好き？"],
            [1.6, 5.5, "春になれば花が咲きますよ"],
            [2.4, 3.4, "なるほど"],
            [6.1, 8.5, "公園に行こう"],
        ]
        self.chinese = ["喜欢花吗？", "到了春天，花就开了。", "原来如此。", "去公园吧。"]
        meta = json.loads(self.audio_file.read_text())
        meta[0] = self.rows
        meta[7] = [["aside", 2.4, 3.4]]
        self.audio_file.write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
        self.calls = []
        self.states = []
        self.output = self.work / "status.json"
        translator = self.engine = Mock()
        translator.converter.convert.side_effect = str
        translator.traditional.convert.side_effect = str
        translator.proofread.side_effect = lambda rows, *_: ([r[3] for r in rows], "reviewed")

        def convert(lines, lang, history, before, after, *args, **options):
            self.calls.append((lines, history, before, after))
            if self.check_timing:
                self.assertEqual(lines, [r[2] for r in options["timing"]])
            return [dict(zip((r[2] for r in self.rows), self.chinese))[s] for s in lines]

        translator.translate.side_effect = convert
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        ctx.enter_context(patch.object(live, "Translator", return_value=translator))
        ctx.enter_context(
            patch.object(live, "load_speech", side_effect=AssertionError("No new ASR expected"))
        )
        ctx.enter_context(patch.object(live, "check"))
        ctx.enter_context(patch.object(live.Performance, "bind"))
        ctx.enter_context(patch.object(live, "allocation", return_value=(2, 2, False)))
        emit = live.write_state

        def record(p, msg, **data):
            emit(p, msg, **data)
            if "rows" in data:
                self.states.append(json.loads(p.read_text("utf-8")))

        ctx.enter_context(patch.object(live, "write_state", side_effect=record))

    def play(self, when=0.0, target="zh", review="off", style="natural", terms=""):
        self.check_timing = style == "natural"
        self.states.clear()
        (self.work / "terms.txt").write_text(terms, "utf8")
        self.output.with_suffix(".pos").write_text(f"{when} 1 9 4 0")
        live.play(
            self.media,
            0,
            self.output,
            "ja",
            self.work,
            "duo",
            target,
            "fast",
            "cpu",
            "sakura",
            review=review,
            style=style,
            lab_root=self.work,
            adaptive=True,
        )
        self.assertTrue(self.states[-1]["done"])
        return self.states[-1]

    def verify(self, state, lines):
        self.assertEqual([r[2] for r in state["rows"]], lines)
        self.assertEqual([r[:2] for r in state["rows"]], [r[:2] for r in self.rows])
        self.assertEqual(state["listen"], [[2.4, 3.4, 8]])
        self.assertEqual("speech-" + state["listen_key"], self.audio_file.parent.name)
        self.assertRegex(state["listen_key"], "^[a-f0-9]{16}$")

    def question(self):
        meta = json.loads(self.audio_file.read_text("utf8"))
        self.rows[0][2] = "どこで待てばいい？"
        self.chinese[0] = "等着就好吗？"
        meta[0] = self.rows
        self.audio_file.write_text(json.dumps(meta, ensure_ascii=False), "utf8")
        self.engine.ask.return_value = {"1": "要在哪儿等？"}

    def test_reviewer_changes_only_failed_question_and_survives_export(self):
        self.question()
        expected = ["要在哪儿等？"] + self.chinese[1:]
        state = self.play(review="on")
        self.verify(state, expected)
        self.engine.ask.assert_called_once()
        self.assertEqual(self.engine.ask.call_args.args[1]["原句"], {"1": self.rows[0][2]})
        self.verify(self.play(review="on"), expected)
        self.engine.ask.assert_called_once()

    def test_optional_check_never_erases_valid_cues_on_failure(self):
        self.question()
        self.engine.ask.side_effect = ValueError("incomplete output")
        self.verify(self.play(review="on"), self.chinese)
        self.engine.ask.assert_called_once()

    def test_do_not_replace_another_style_or_a_glossary(self):
        self.question()
        self.verify(self.play(review="on", style="faithful"), self.chinese)
        self.verify(self.play(review="on", terms="花=鲜花"), self.chinese)
        self.verify(self.play(review="off"), self.chinese)
        self.engine.ask.assert_not_called()

    def test_translated_and_early_rows(self):
        self.verify(self.play(), self.chinese)
        self.assertTrue(
            any(len(s["rows"]) == 3 and s["listen"] == [[2.4, 3.4, 8]] for s in self.states if not s["done"])
        )
        self.assertEqual(len(self.calls), 4)
        for lines, history, before, after in self.calls:
            if any(s in [r[2] for r in self.rows[1:3]] for s in lines):
                self.assertEqual(len(lines), 1)
                self.assertFalse(history or before or after)
        self.verify(self.play(), self.chinese)
        self.assertEqual(len(self.calls), 4)

    def test_original_reopens_with_both_voices(self):
        self.play()
        self.verify(self.play(target="original"), [r[2] for r in self.rows])
        self.assertEqual(len(self.calls), 4)

    def test_seek_inside_nested_speech(self):
        self.verify(self.play(2.7), self.chinese)
        first = next(s for s in self.states if s["rows"])
        self.assertEqual([x[2] for x in first["rows"]][:2], self.chinese[1:3])
        self.assertEqual(first["listen"], [[2.4, 3.4, 8]])

    def test_manual_edit_suppresses_marks(self):
        self.play()
        (file,) = list((self.work / "Subtitles").glob("*.original.srt"))
        file.write_text(file.read_text("utf-8").replace("なるほど", "変更した"), "utf-8")
        saved = self.play(target="original")
        self.assertEqual(saved["rows"][2][2], "変更した")
        self.assertFalse(saved["listen"])

    def test_missing_or_corrupt_source_log_never_overrides_export(self):
        self.play()
        self.audio_file.write_text("{", "utf-8")
        saved = self.play(target="original")
        self.assertFalse(saved["listen"])
        self.assertEqual([r[2] for r in saved["rows"]], [r[2] for r in self.rows])
        self.audio_file.unlink()
        self.assertFalse(self.play(target="original")["listen"])

    def test_timing_edits_and_extra_lines(self):
        self.play()
        (file,) = list((self.work / "Subtitles").glob("*.original.srt"))
        original = file.read_text("utf-8")
        for text in [
            original.replace("02,400", "02,450"),
            original.rstrip() + "\n\n5\n00:00:08,600 --> 00:00:08,950\n追記\n\n",
        ]:
            file.write_text(text, "utf-8")
            self.assertFalse(self.play(target="original")["listen"])
