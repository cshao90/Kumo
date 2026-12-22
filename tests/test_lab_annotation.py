"""Audio-only Chinese rendering of an isolated response or a sound label."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import live


def render(src, text, lang="ja", target="zh", terms="", speech=True):
    return live.chinese_display(src, text, lang, target, terms, from_speech=speech)


class SpeechAnnotations(unittest.TestCase):
    def test_made_up_content(self):
        for raw, invented, expected in [
            ("あ", "爱", "啊"), ("アァ!", "我来了", "啊！"), ("ぁ？", "要吃吗？", "啊？"),
            ("あー…", "他走了", "啊…"), ("ｱｯ！", "他", "啊！"), ("あ！?", "等会", "啊？"),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(render(raw, invented), expected)
                self.assertEqual(render(raw, expected), expected)

    def test_already_a_response(self):
        for line in ("什么？", "是啊，", "哦！", "啊", "哎呀", "啊哈", "真的嗎？",
                     "嗯", "原来如此", "诶～", "噢", "好吧", "「あ」", "A", "Ａ", "我知道了", "这样啊", "是这样啊！"):
            self.assertEqual(render("あ", line), line)

    def test_questions_and_ellipsis(self):
        for raw in ("あ……？", "ぁー?", "ア⋯⋯？", "ア⋯？", "あ？⋯", "あ…！？", "あっ？", "ｱｧ?"):
            for invented in ("知道了", "可以", "没问题！", "沒問題！", "答应他", "把门关上"):
                self.assertEqual(render(raw, invented), "啊？")
            for value in ("啊？", "是吗？", "可以？", "真的吗？", "咦？"):
                self.assertEqual(render(raw, value), value)
        self.assertEqual(render("あ……", "我马上就来"), "啊…")
        self.assertEqual(render("あ⋯⋯", "我马上就来"), "啊…")
        self.assertEqual(render("あ…！", "我马上就来"), "啊！")
        self.assertEqual(render("㋐", "第一个选项"), "第一个选项")
        self.assertEqual(render("ア", "Ⓐ"), "Ⓐ")

    def test_surprise_is_not_consent(self):
        from discourse import protect_reaction
        for raw in ("あっ", "あっ！", "アッ!", "ｱｯ", "あーっ", "ぁっ……"):
            expected = "啊！" if raw.endswith(("！", "!")) else "啊…" if "…" in raw else "啊"
            for line in ("没问题！", "沒問題", "我知道了", "可以", "好吧", "我收到啦", "行"):
                with self.subTest(raw=raw, line=line):
                    self.assertEqual(render(raw, line), expected)
                    if raw.startswith("あっ"):
                        self.assertEqual(protect_reaction(raw, line, spoken=True), expected)
        for line in ("沒問題！", "没问题", "收到！"):
            self.assertEqual(render("あ", line), "啊")
            self.assertEqual(protect_reaction("はい", line, spoken=True), line)
        self.assertEqual(render("あっ", "啊，对了"), "啊，对了")

    def test_natural_preserves_spoken_interjection(self):
        from unittest.mock import Mock
        from contextual import Translator
        from discourse import protect_reaction

        for value in ("哎喲！", "哇塞！", "唉！", "哎唷！", "啊——", "『啊！』", "“噢！”", "对啊", "A"):
            self.assertEqual(render("あっ", value), value)
            self.assertEqual(protect_reaction("あっ", value, spoken=True), value)
            self.assertEqual(render("アッ", value), value)
        self.assertEqual(protect_reaction("あっ？", "好的", spoken=True), "啊？")
        self.assertEqual(protect_reaction("あっ", "哇塞！"), "啊")
        mt = Translator(Path("models"), 2, mt="sakura")
        mt.ask = Mock(return_value={"1": "哇塞！"})
        mt.spoken_reactions = True
        args = (["あっ"], "ja", [], "", "")
        self.assertEqual(mt.translate(*args, timing=[(0., .7, "あっ")]), ["哇塞！"])
        mt.spoken_reactions = False
        self.assertEqual(mt.translate(*args, timing=[(0., .7, "あっ")]), ["啊"])

    def test_corresponding_sound(self):
        for src, zh, hant in [
            ("COUGH カフ", "咳嗽声", "咳嗽聲"), ("[COUGH]", "咳嗽声", "咳嗽聲"),
            ("【COUGHING】 ゴホッ", "咳嗽声", "咳嗽聲"),
            ("[COUGH]カフ", "咳嗽声", "咳嗽聲"), ("COUGH ゴホゴホッ", "咳嗽声", "咳嗽聲"),
            ("【SNEEZE】ハックシューン", "喷嚏声", "噴嚏聲"),
            ("(SNEEZING)", "喷嚏声", "噴嚏聲"), ("SNEEZE クシュン", "喷嚏声", "噴嚏聲"),
            ("APPLAUSE パチパチ", "掌声", "掌聲"), ("[CLAPPING]", "掌声", "掌聲"),
            ("[LAUGHTER]!", "笑声", "笑聲"), ("LAUGHING フフッ", "笑声", "笑聲"),
        ]:
            self.assertEqual(render(src, "咳，咖啡"), f"（{zh}）")
            self.assertEqual(render(src, "无关", target="zh-Hant"), f"（{hant}）")
            self.assertEqual(render(src, f"（{zh}）"), f"（{zh}）")

    def test_unlabelled_or_ambiguous(self):
        for src in ("それはあ", "『あ』", "「あ」", "あ、あの", "あの", "あい", "アイ",
                    "ああ", "え", "カフ", "コーヒー", "カフェ", "COUGH", "COUGH カフェ",
                    "COUGHカフ", "[COUGH]カフェ", "【SNEEZE】クシュンと", "COUGH カフを飲む", "COUGH ゴホッ です", "COUGH ハハ", "『COUGH カフ』",
                    "A COUGH カフ", "cough カフ", "COUGH] カフ", "【COUGH)", "[LAUGHTER] hi",
                    "[LAUGHTER]?", "SNEEZE フフッ", "【COUGH】\nはい", "あ\nあ", "COUGH\nカフ"):
            self.assertEqual(render(src, "我的咖啡"), "我的咖啡", src)

    def test_other_branches(self):
        for src in ("あ", "COUGH カフ", "[APPLAUSE]"):
            for opts in (dict(lang="en"), dict(target="de"), dict(target="original"), dict(terms="愛=爱"),
                         dict(speech=False)):
                self.assertEqual(render(src, "爱", **opts), "爱")
            self.assertEqual(live.chinese_display(src, "爱", "ja", "zh"), "爱")
            for line in ("", " ", live.RAW + src):
                self.assertEqual(render(src, line), line)

    def test_cached_audio_open_and_text_track_are_separate(self):
        import hashlib
        import json
        import wave
        from contextlib import ExitStack
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import evidence

        with TemporaryDirectory() as tmp, ExitStack() as stack:
            output = Path(tmp)
            movie = output / "test.wav"
            with wave.open(str(movie), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", ""))
                f.writeframes(bytes(16000 * 2 * 8))
            stat = movie.stat()
            key = f"{movie.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|0|ja|duo|{live.JP_TIMING_REVISION}|"
            key += f"{evidence.REVISION}|{evidence.ADAPTIVE_REVISION}"
            digest = hashlib.sha256(key.encode()).hexdigest()[:16]
            cache = output / "Subtitles" / ".cache" / ("speech-" + digest)
            cache.mkdir(parents=True)
            lines = [[0.25, 0.85, "あ"], [1.0, 1.65, "COUGH カフ"], [2.25, 4.0, "何か聞こえましたか？"],
                     [5.0, 6.1, "コーヒーはどこにありますか？"], [6.4, 7.4, "あっ"]]
            record = [lines, "", "", "ja", [0., 8.], live.RECALL]
            stored = cache / "0.asr"
            stored.write_text(json.dumps(record), encoding="utf8")
            lookup = dict(zip([s for a, b, s in lines], ["爱", "咖啡", "听到什么了吗？", "咖啡在哪儿？", "哇塞！"]))
            original = [[a, b, lookup[s]] for a, b, s in lines]
            normal = [[a, b, t] for a, b, t in original]
            normal[0][2], normal[1][2] = "啊", "（咳嗽声）"

            class Engine:
                def __init__(self, *a, **kw):
                    pass

                def translate(self, items, *a, **kw):
                    return [lookup[item] for item in items]

            status = output / "lab.json"
            status.with_suffix(".pos").write_text("0 1 8 0 1 0", "ascii")
            stack.enter_context(patch.object(live, "Translator", Engine))
            stack.enter_context(patch.object(live, "check"))
            stack.enter_context(patch.object(live, "load_speech", side_effect=AssertionError()))
            stack.enter_context(patch.object(live.Performance, "bind"))

            def run(engine, timed):
                live.play(movie, 0, status, "ja", output, "duo", "zh", "fast", "cpu", engine,
                          review="off", lab_root=output, adaptive=True, prefer_jp_text=timed, require_jp_text=timed)
                final = json.loads(status.read_bytes())
                self.assertTrue(final["done"])
                expected = list(original if timed else normal)
                if timed and engine == "sakura":
                    expected[-1] = expected[-1][:2] + ["啊"]
                self.assertEqual(final["rows"], expected)
                self.assertEqual(live.saved_rows(Path(final["file"])), final["rows"])
                self.assertEqual(json.loads(stored.read_bytes()), record)
                if timed:
                    self.assertEqual(final["jp_lines"], list(lookup))
                return final["file"]

            for engine in ("hy", "sakura"):
                path = run(engine, False)
                with patch.object(live, "Translator", side_effect=AssertionError()):
                    self.assertEqual(run(engine, False), path)
                    existing = Path(path)
                    edited = [list(row) for row in normal]
                    edited[0][-1] = "手工保留"
                    existing.write_text(live.srt(edited, 2), encoding="utf-16")
                    saved = existing.read_bytes()
                    live.play(movie, 0, status, "ja", output, "duo", "zh", "fast", "cpu", engine,
                              review="off", lab_root=output, adaptive=True)
                    self.assertEqual(json.loads(status.read_bytes())["rows"], edited)
                    self.assertEqual(existing.read_bytes(), saved)
                    existing.rename(existing.with_suffix(".prior"))
                    self.assertEqual(run(engine, False), path)
                movie.with_suffix(".ja.srt").write_text(live.srt(lines, 2), "utf8")
                self.assertNotEqual(run(engine, True), path)
