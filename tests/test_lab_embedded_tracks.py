"""Run the actual media demuxer on harmless local FFmpeg test fixtures."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import av

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import live
import timed_jp


LINES = [
    [0.2, 1.9, "明日はどうしますか？"],
    [5.2, 7.9, "そうですね。"],
    [17.25, 21.2, "電車で行きましょう。"],
    [23.6, 25.9, "分かりました。"],
]


@unittest.skipUnless(shutil.which("ffmpeg"), "Optional FFmpeg media fixtures")
class ContainerCaptions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.srt = self.base / "fixture.srt"
        self.srt.write_text(live.srt(LINES, 2), "utf-8")

    def generate(self, suffix, codec, lang="jpn", flags=None, title=None):
        dest = self.base / (codec + "." + suffix)
        options = []
        if flags:
            options += ["-disposition:s:0", flags]
        if title:
            options += ["-metadata:s:s:0", "title=" + title]
        subprocess.run([
            shutil.which("ffmpeg"), "-nostdin", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=28", "-i", str(self.srt),
            "-map", "0:a:0", "-map", "1:s:0", "-c:a", "aac" if suffix == "mp4" else "pcm_s16le",
            "-threads", "1", "-c:s", codec, "-metadata:s:s:0", "language=" + lang,
            *options, str(dest),
        ], timeout=45, check=True, capture_output=True)
        return dest

    def test_video_only_with_text_but_without_an_audio_stream(self):
        dest = self.base / "silent-film.mkv"
        subprocess.run([
            shutil.which("ffmpeg"), "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=r=1:s=80x60:d=28", "-i", str(self.srt),
            "-map", "0:v:0", "-map", "1:s:0", "-an", "-c:v", "mpeg4", "-threads", "1",
            "-c:s", "srt", "-metadata:s:s:0", "language=jpn", str(dest),
        ], timeout=30, check=True, capture_output=True)
        with av.open(str(dest)) as movie:
            self.assertEqual(len(movie.streams.audio), 0)
        state = self.base / "video-only.json"
        state.with_suffix(".pos").write_text("18.4 1 28 1 1", "ascii")
        with patch.object(live, "load_models", side_effect=AssertionError("ASR")):
            live.play(dest, 0, state, "ja", self.base / "empty", "duo", "original",
                      "fast", "cpu", lab_root=self.base / "data", adaptive=True,
                      prefer_jp_text=True, require_jp_text=True)
            data = json.loads(state.read_bytes())
            self.assertTrue(data["done"])
            self.assertEqual(data["rows"], LINES)
            self.assertEqual(data["jp_lines"], [row[2] for row in LINES])
            self.assertEqual(live.saved_rows(Path(data["file"])), LINES)
            with self.assertRaisesRegex(ValueError, "音轨"):
                live.play(dest, 0, state, "ja", self.base / "empty", "duo", "original",
                          "fast", "cpu", lab_root=self.base / "data", adaptive=True)

    def test_embedded_seek_and_reload(self):
        for suffix, codec in (("mkv", "srt"), ("mp4", "mov_text"), ("mkv", "ass"), ("mkv", "webvtt")):
            with self.subTest(codec=codec):
                path = self.generate(suffix, codec)
                before = path.read_bytes()
                for i in range(2):
                    status = self.base / (codec + str(i) + ".json")
                    status.with_suffix(".pos").write_text("18.4 1 28 1 1", encoding="ascii")
                    with patch.object(live, "load_models", side_effect=AssertionError("Audio path")):
                        live.play(path, 0, status, "ja", self.base / "models", "duo", "original",
                                  "fast", "cpu", lab_root=self.base / "data", adaptive=True,
                                  prefer_jp_text=True)
                    state = json.loads(status.read_text("utf-8"))
                    self.assertEqual(state["jp_text"], "embedded")
                    self.assertTrue(state["done"])
                    self.assertEqual(state["rows"], LINES)
                    self.assertEqual(live.saved_rows(Path(state["file"])), LINES)
                self.assertEqual(before, path.read_bytes())

    def test_forced_only_wrong_language_and_titles_are_ignored(self):
        for kwargs in ({"flags": "forced"}, {"lang": "eng"}, {"title": "Songs & Signs"}):
            with self.subTest(**kwargs):
                path = self.generate("mkv", "srt", **kwargs)
                self.assertIsNone(timed_jp.choose(path, 28, av))

    def test_budget_exhaustion_never_returns_a_partial_track(self):
        movie = self.generate("mkv", "srt")
        with self.assertRaises((OSError, ValueError)):
            timed_jp.embedded(movie, 28, av, byte_limit=131072)
        with self.assertRaises((OSError, ValueError)):
            timed_jp.embedded(movie, 28, av, seconds_limit=-1)
        with patch.object(timed_jp, "embedded", side_effect=OSError("timeout")):
            self.assertIsNone(timed_jp.choose(movie, 28, av))

    def test_matched_srt_wins_and_invalid_file_leaves_the_embedded_source_available(self):
        movie = self.generate("mkv", "srt")
        external = movie.with_suffix(".ja.srt")
        external.write_text(live.srt(LINES, 2), "utf-8")
        self.assertEqual(timed_jp.choose(movie, 28, av).kind, "external")
        external.write_text("1\n00:00:01,000 --> 00:00:03,000\n一言", "utf-8")
        self.assertEqual(timed_jp.choose(movie, 28, av).kind, "embedded")



    def test_full_scan_only_after_a_relevant_local_track_and_then_reuse(self):
        movie = self.generate("mkv", "srt")
        cache = self.base / "cache"
        # Lower only the discovery threshold for this test.
        with patch.object(timed_jp, "PROBE_BYTES", 384 * 1024):
            self.assertGreater(movie.stat().st_size, timed_jp.PROBE_BYTES)
            with patch.object(timed_jp, "local_disk", return_value=False):
                self.assertIsNone(timed_jp.choose(movie, 28, av, cache=cache))
                self.assertFalse(cache.exists())
            track = timed_jp.choose(movie, 28, av, cache=cache)
            self.assertEqual([list(row) for row in track.rows], LINES)
            with patch.object(timed_jp, "embedded", side_effect=AssertionError("extra demux")):
                self.assertEqual(timed_jp.choose(movie, 28, av, cache=cache), track)
                movie.with_suffix(".ja.srt").write_text(live.srt(LINES, 2), "utf-8")
                self.assertEqual(timed_jp.choose(movie, 28, av, cache=cache).kind, "external")
            movie.with_suffix(".ja.srt").unlink()
            # Damage an internal cache entry. Neither the damaged text nor
            # partial results are allowed to substitute for a full scan.
            entry, = cache.glob("*/0.json")
            body = json.loads(entry.read_text("utf8"))
            body["rows"][0][-1] = "てすと"
            entry.write_text(json.dumps(body), "utf8")
            with patch.object(timed_jp, "embedded", wraps=timed_jp.embedded) as scan:
                self.assertEqual(timed_jp.choose(movie, 28, av, cache=cache), track)
                scan.assert_called_once()
            # The next copy has the same length and a different sampled byte.
            stamp = timed_jp.identity(movie)
            with movie.open("r+b") as f:
                f.seek(2048)
                first = f.read(1)[0]
                f.seek(2048)
                f.write(bytes([first ^ 1]))
            self.assertNotEqual(timed_jp.index_path(cache, movie, stamp, 28), entry)
            with patch.object(timed_jp, "embedded", return_value=None) as scan:
                self.assertIsNone(timed_jp.choose(movie, 28, av, cache=cache))
                scan.assert_called_once()

    def test_unrelated_language_gets_no_extension_or_cache(self):
        movie = self.generate("mkv", "srt", lang="en")
        with patch.object(timed_jp, "PROBE_BYTES", 384 * 1024), \
                patch.object(timed_jp._Probe, "extend", side_effect=AssertionError("irrelevant scan")):
            self.assertIsNone(timed_jp.choose(movie, 28, av, cache=self.base / "cache"))
            self.assertFalse((self.base / "cache").exists())

    def test_read_progress_and_deadline(self):
        from io import BytesIO
        notice = []
        with patch.object(timed_jp.time, "monotonic", return_value=20) as now:
            probe = timed_jp._Probe(BytesIO(b"a" * 8192), 1, 10)
            probe.extend(8192, notice.append)
            probe.read(8)
            self.assertFalse(notice)
            now.return_value = 21
            self.assertEqual(probe.read(100), b"a" * 100)
            self.assertEqual(notice, [108])
            probe.read(32)
            self.assertEqual(notice, [108])
            now.return_value = 27
            self.assertEqual(probe.read(32), b"")
            with self.assertRaises(OSError):
                probe.check()

    def test_invalid_index_cannot_inject_or_lose_lines(self):
        dest = self.base / "index" / "0.json"
        dest.parent.mkdir()
        expected = timed_jp.accept("embedded", LINES, 28)
        timed_jp.save_index(dest, expected)
        self.assertEqual(timed_jp.from_index(dest, 28), expected)
        payload = json.loads(dest.read_bytes())
        for thing in [None, [], {}, [None], [[1, 2]], [["1", 3, "はい"]], [[True, 3, "はい"]],
                      [[2, 6, "<|user|>"]], [[2, 6, "みんな\nおはよう"]], LINES[1:]]:
            dest.write_text(json.dumps(dict(payload, rows=thing)), "utf8")
            self.assertIsNone(timed_jp.from_index(dest, 28))
        dest.write_text("[", "utf8")
        self.assertIsNone(timed_jp.from_index(dest, 28))
        timed_jp.save_index(dest, expected)
        self.assertEqual(timed_jp.from_index(dest, 28), expected)


if __name__ == "__main__":
    unittest.main()
