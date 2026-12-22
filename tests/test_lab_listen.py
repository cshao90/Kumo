"""Do not turn internal evidence into subtitle text or train on uncertain context."""

import json, unittest, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import acoustic, evidence as e, agreement as g


def recorded(engine, t, s):
    return g.Reading(engine, 0.0, tuple(g.Point(t + 0.12 * i, c, 0.90) for i, c in enumerate(s)))


class Listening(unittest.TestCase):
    def test_no_hallucinations_in_inspection_index(self):
        events = [
            ("disputed", 1.0, 2.0),
            ("fill", 2.0, 3.0),
            ("loop", 2.0, 3.0),
            ("overlap", 2.0, 2.2),
            ("rate", 4.0, 4.1),
            ("overlap", 4.0, 5.0),
            ("weak", 6.0, 7.0),
            ("change", 1.5, 1.5),
        ]
        points = [(1.0, 2.0, 1), (2.0, 3.0, 3), (4.0, 5.0, 7), (6.0, 7.0, 2)]
        self.assertEqual(e.checkpoints(events), points)
        self.assertEqual(e.collect({1: {"listen": points}, 2: {"listen": points}, 3: {}}), points)
        self.assertEqual(e.safe_points(points, 1.0, 7.0), points)
        for bad in (
            [(1, 2, 0)],
            [(0, 1, True)],
            [(0, 1, "candidate")],
            [(0, float("nan"), 4)],
            [(4, 6, 2), (1, 22, 2)],
            [(0, 1, 10)],
            [(2, 2, 1)],
            ["hi"],
            [1],
            [[0, 10**340, 1]],
            points * 100,
        ):
            self.assertEqual(e.safe_points(bad, 0.0, 7.0), [])

    def test_listening_only_signals_never_control_translation(self):
        marker = ("unheard", 1.4, 2.7)
        other = ("disputed", 0.4, 1.4)
        values = [other,marker]
        record = [[], "", "", "ja", [0, 3], [], [], values]
        points = [(0.4, 1.4, 1), (1.4, 2.7, 9)]
        self.assertEqual(e.checkpoints(values),points)
        self.assertEqual(e.safe_points(points,0,3),points)
        self.assertEqual(e.for_translation(values),[other])
        self.assertFalse(e.for_translation([marker]))
        part = dict(limits=[0,3],listen=points)
        self.assertEqual(e.context_guards(part,record),[other])
        self.assertEqual(e.context_guards(part,None),[other])
        self.assertEqual(e.context_guards(dict(limits=[0,3],listen=[points[-1]]),None),[])
        self.assertEqual(record[-1],values)

    def test_timestamps_are_bound_to_the_export(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dest = folder / "caption.srt"
            dest.write_text("local")
            meta = folder / "review.meta"
            self.assertFalse(e.saved_points(folder, dest, 15))
            meta.write_text(json.dumps(dict(stamp=dest.stat().st_mtime_ns, listen=[[10, 12, 4]])))
            self.assertEqual(e.saved_points(folder, dest, 15), [(10, 12, 4)])
            self.assertFalse(e.saved_points(folder, dest, 11))
            meta.write_text(json.dumps(dict(stamp=0, listen=[[10, 12, 4]])))
            self.assertFalse(e.saved_points(folder, dest, 15))
            for corrupt in ("[null]", "{}", "{"):
                meta.write_text(corrupt)
                self.assertFalse(e.saved_points(folder, dest, 15))

    def test_gap_must_have_two_detectors_and_two_decoder_families(self):
        x = np.zeros((500, 5), "f")
        x[110:340, 0] = x[110:340, 2] = 0.93
        a = acoustic.SpeechMap(0.0, 5.0, 0.01, x)
        w1 = recorded("sense", 1.45, "すぐ来ます")
        w2 = recorded("reazon", 1.5, "そう思います")
        v = e.View(a, 0.0, 5.0, np.ones(158), [w1, w2])
        rows = [[0.0, 1.0, "待って"], [4.0, 5.0, "そうなの？"]]

        def fields():
            return list(e.weak_regions(rows, v, 0.0, 5.0))

        event = fields()
        self.assertEqual(len(event), 1)
        self.assertEqual(event[0][0], "weak")
        self.assertEqual(list(e.partitions(rows, event)), [(0, 1), (1, 2)])
        self.assertFalse(e.trusted_context(rows[:1], event, -1, 4.0))
        self.assertFalse(e.trusted_context(rows[1:], event, 1, 1.0))
        self.assertEqual(e.trusted_context(rows, event, -1), rows[1:])
        self.assertEqual(e.trusted_context(rows, event, 1), rows[:1])
        self.assertEqual(e.clauses(rows, event, lambda items: [items[0]]), rows)
        with_cue = rows + [[1.0, 3.5, "すぐ来ます"]]
        self.assertFalse(list(e.weak_regions(with_cue, v, 0.0, 5.0)))
        for duplicate in (
            replace(w1, window=0.1),
            recorded("reazon", 1.4, "あああ"),
            recorded("reazon", 3.0, "いいかな"),
            recorded("reazon", 1.6, "ご視聴ありがとうございました"),
        ):
            v.readings = [w1, duplicate]
            self.assertFalse(fields())
        v.readings = [w1, w2]
        v.vad[:] = 0.0
        self.assertFalse(fields())
        v.vad[:] = 1.0
        x[:] = 0.0
        self.assertFalse(fields())

    def test_gap_separates_review_without_erasing_either_side(self):
        rows = [[0.0, 1.0, "用意して", "准备一下"], [3.0, 4.0, "了解", "明白"]]
        seen = []

        def method(block, lang, past, future, *a):
            seen.append((len(past), len(block), len(future)))
            return [row[3] for row in block], "reviewed"

        out, status = e.isolated_review(
            method, rows, "ja", [], [], "", "zh", lambda: False, [("weak", 1.2, 2.8)]
        )
        self.assertEqual(seen, [(0, 1, 0), (0, 1, 0)])
        self.assertEqual((out, status), (["准备一下", "明白"], "reviewed"))


if __name__ == "__main__":
    unittest.main()
