"""Speaker-change evidence, anti-merging and measurement invariants."""

import sys, unittest
from pathlib import Path
from dataclasses import replace
import numpy as np

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "pkg"), str(root)]
import acoustic, agreement as g, evidence
from lab.score import evaluate, turn_score


def handoff(gap=34, switch=True, overlap=0.02, confidence=0.94):
    x = np.zeros((460, 5), "f")
    x[10:125, 2] = confidence
    x[125 + gap : 430, 2 + int(switch)] = confidence
    x[:, 0] = x[:, 2] + x[:, 3]
    x[:, 1] = overlap
    return acoustic.SpeechMap(2.0, 6.60, 0.01, x)


def reading(s, t, w=2.0):
    return g.Reading("sense", w, tuple(g.Point(t + 0.1 * i, c, 0.93) for i, c in enumerate(s)))


class SpeakerTransitions(unittest.TestCase):
    def test_pause_centred_on_voiced_shoulders(self):
        times = handoff().changes(2.0, 6.6)
        self.assertEqual(len(times), 1)
        self.assertAlmostEqual(times[0], 3.42)
        self.assertFalse(handoff().changes(3.5, 6.6))
        self.assertEqual(len(handoff(9).changes(2.0, 6.6)), 1)

    def test_gap_does_not_create_a_new_speaker(self):
        for view in [handoff(122), handoff(switch=False), handoff(confidence=0.55), handoff(overlap=0.36)]:
            self.assertFalse(view.changes(2.0, 6.6))

    def test_reply_in_one_ctc_window_across_two_readings(self):
        row = [2.4, 4.4, "帰ります？はい"]
        a = reading("帰ります", 2.76)
        b = reading("はい", 3.78)
        t = handoff().changes(2.0, 6.6)
        out = g.cut_dialogue(row, t, [b, a])
        self.assertEqual([line[2] for line in out], ["帰ります？", "はい"])
        self.assertEqual(out[0][1], out[1][0])
        self.assertEqual(out[1][1], row[1])
        for extra in [
            replace(b, window=3.0),
            replace(b, engine="reazon"),
            replace(b, units=(replace(b.units[0], anchored=False), *b.units[1:])),
            reading("はい", 4.2),
            reading("そう", 3.78),
        ]:
            self.assertEqual(g.cut_dialogue(row, t, [a, extra]), [row])
        self.assertEqual(g.cut_dialogue(row, t, [a, reading("お", 3.2), b]), [row])
        self.assertEqual(g.cut_dialogue(row, [], [a, b]), [row])

    def test_an_internal_possessive_particle_cannot_end_a_turn(self):
        left = reading("家族の", 2.86)
        right = reading("名前", 3.78)
        row = [2.4, 4.4, "家族の名前"]
        self.assertEqual(g.cut_dialogue(row, [3.4], [left, right]), [row])

    def test_turn_boundaries_block_context_rejoining(self):
        rows = [[1.0, 2.0, "帰ります？"], [2.0, 3.0, "はい"]]

        def join(lines):
            return [[lines[0][0], lines[-1][1], "".join(l[2] for l in lines)]]

        self.assertEqual(evidence.clauses(rows, [("change", 2.0, 2.0)], join), rows)
        self.assertEqual(len(evidence.clauses(rows, [], join)), 1)


class Score(unittest.TestCase):
    def test_no_reward_for_dropping_one_side(self):
        ref = [[0.0, 1.0, "先生？"], [1.0, 2.0, "はい"], [2.0, 3.0, "ここです"]]
        flags = [True, True]
        self.assertEqual(
            turn_score(ref, ref, flags), dict(changes=2, missing_side=0, separate=2, mixed=0, mixed_two=0)
        )
        self.assertEqual(turn_score(ref, [ref[0], ref[2]], flags)["missing_side"], 2)
        mixed = [[0.0, 2.0, "先生はい"], ref[2]]
        self.assertEqual(
            turn_score(ref, mixed, flags), dict(changes=2, missing_side=0, separate=1, mixed=1, mixed_two=1)
        )
        self.assertEqual(evaluate(ref, mixed).summary()["cer"], 0.0)
        self.assertEqual(turn_score(ref, [[0.0, 2.0, "先生は"], ref[2]], flags)["mixed_two"], 0)
        with self.assertRaises(ValueError):
            turn_score(ref, ref, [True])
        with self.assertRaises(ValueError):
            turn_score(ref, ref, [2, 1])

    def test_reference_text_and_empty_regions(self):
        refs = [[0.0, 1.0, "(F あの)"], [1.0, 2.0, "[SPEAKER1]"], [2.0, 3.0, "甲丁"]]
        self.assertEqual(turn_score(refs, refs, [True, True])["missing_side"], 2)
        stats = evaluate(refs, [[2.0, 3.0, "甲丁乙"]]).summary()
        for k, v in {
            "chars": 4,
            "matches": 2,
            "delete": 2,
            "insert": 1,
            "no_match": 1,
            "empty_window": 1,
        }.items():
            self.assertEqual(stats[k], v)
        with self.assertRaises(ValueError):
            evaluate(refs, [[3.0, 3.0, "甲"]])


if __name__ == "__main__":
    unittest.main()
