from pathlib import Path
from types import SimpleNamespace as Obj
import unittest, sys, numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import agreement as g, acoustic as a, evidence as e


def read(s, t=3.0, when=0.14, c="sense", p=0.96):
    return g.Reading(c, 0.0, tuple(g.Point(t + i * when, w, p) for i, w in enumerate(s)))


class Bridges(unittest.TestCase):
    def test_only_move_to_acoustic_onset(self):
        w = [
            Obj(start=0.93, end=1.2, word="海"),
            Obj(start=3.15, end=3.4, word="外"),
            Obj(start=3.4, end=4.0, word="にも"),
        ]
        edges = list(g.cut_words([Obj(words=w)], 0.0, 1.0, 5.0, inside=True))
        self.assertEqual(edges, [(1.0, 1.2, "海", 3.15, "外に")])
        vals = np.zeros((500, 5), "f")
        vals[265:, 0] = vals[265:, 2] = 0.97
        view = a.SpeechMap(0.0, 5.0, 0.01, vals)
        rows = [[1.0, 1.2, "海"], [3.15, 4.0, "外にも"]]
        checks = [read("海外にも")]
        voice = lambda u, v: 0.0 if v < 2.6 else v - u
        original = g.reconcile(rows, checks, 1.0, 5.0, view, voice, lambda s: True)
        self.assertEqual(original[0], rows)
        revised = g.reconcile(rows, checks, 1.0, 5.0, view, voice, lambda s: True, edges=edges)
        self.assertEqual(revised[0], [[2.86, 4.0, "海外にも"]])
        self.assertEqual(revised[1], [("onset", 1.0, 2.86)])
        for alt, voiced in [
            ([], voice),
            (checks, lambda x, y: y - x),
            ([read("海水にも")], voice),
            ([read("海外にも", p=0.20)], voice),
        ]:
            keep, events = g.reconcile(rows, alt, 1.0, 5.0, view, voiced, lambda s: True, edges=edges)
            self.assertEqual(keep, rows)
            self.assertFalse(events)
        vals[260:, 1] = 0.8
        keep, _ = g.reconcile(rows, checks, 1.0, 5.0, view, voice, lambda s: True, edges=edges)
        self.assertEqual(keep, rows)

    def test_clauses_require_an_audible_continuation(self):
        u = [0.0, 1.52, "空が暗く"]
        v = [1.56, 2.5, "なりました"]
        self.assertTrue(e.visible_bridge(u, v, [read(u[2] + v[2], 1.04)]))
        self.assertFalse(e.visible_bridge(u, v, []))
        self.assertFalse(e.visible_bridge(u, v, [read(u[2] + v[2], 8.0)]))
        joined = [("join", u[1], v[0])]
        self.assertEqual(e.clauses([u, v], joined, lambda r: r), [[0.0, 2.5, "空が暗くなりました"]])
        for tag in [("change", 1.48, 1.48), ("disputed", 0.7, 1.3), ("overlap", 1.4, 1.51)]:
            self.assertEqual(e.clauses([u, v], joined + [tag], lambda r: r), [u, v])

    def test_no_invented_cross_speaker_exchanges(self):
        for part in ("はい", "いいえ", "俺だよ", "あの人です", "いやです"):
            self.assertFalse(
                e.visible_bridge(
                    [0, 1.0, "この話について"], [1.0, 2.0, part], [read("この話について" + part, 0.20)]
                )
            )
        self.assertFalse(
            e.visible_bridge(
                [0.0, 1.0, "この話について？"],
                [1.0, 2.0, "それでね"],
                [read("この話についてそれでね", 0.20)],
            )
        )

    def test_sustained_offset_is_not_carte_blanche(self):
        first = read("大きな窓を開ける", 0.3, 0.18, "reazon")
        self.assertIsNotNone(g.aligned(first, read(first.text, 0.70, 0.18)))
        for q in (
            read(first.text, 1.4, 0.18),
            read(first.text, 4.1, 0.18),
            read("大きい扉を閉める", 0.75, 0.18),
        ):
            self.assertFalse(list(g.pairings([first, q])))
        short = read("大丈夫", 0.3, 0.2, "reazon")
        self.assertIsNone(g.aligned(short, read(short.text, 0.7, 0.2)))

    def test_confirmed_yes_is_not_replaced_by_unrelated_content(self):
        primary = [1.0, 2.0, "はい"]
        witnesses = [read("ここへ来て", 1.1, c=x) for x in ("reazon", "sense")]
        self.assertIsNone(g.candidate_at(primary, witnesses))


if __name__ == "__main__":
    unittest.main()
