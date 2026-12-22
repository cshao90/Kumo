"""Auditable Japanese character error and cue coverage measures, no dependencies."""

from __future__ import annotations
from dataclasses import dataclass, asdict
from collections import Counter
from pathlib import Path
import json, re, unicodedata, sys, math


def normalize(text, ref=False):
    if ref:
        text = re.sub(r"\[[A-Z_]+[0-9]+\]", "", text)
        text = re.sub(r"\((?:F|D|\?)\s*([^)]*)\)", r"\1", text)
    return "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c)[0] in "LMN")


def edit_path(gold, hyp):
    """Use diagonal, then deletion, then insertion as deterministic tiebreakers."""
    n = len(hyp)
    if len(gold) * n > 30_000_000:
        raise ValueError("Score short recordings independently")
    pred = [bytearray([3]) * (n + 1)]
    prior = list(range(n + 1))
    for i, x in enumerate(gold, 1):
        row = [i]
        ops = bytearray(n + 1)
        ops[0] = 2
        for j, y in enumerate(hyp, 1):
            cost = int(x != y)
            best = prior[j - 1] + cost
            op = cost
            if prior[j] + 1 < best:
                op, best = 2, prior[j] + 1
            if row[-1] + 1 < best:
                op, best = 3, row[-1] + 1
            row.append(best)
            ops[j] = op
        pred.append(ops)
        prior = row
    i, j = len(gold), n
    path = []
    while i or j:
        op = pred[i][j]
        i -= int(op != 3)
        j -= int(op != 2)
        path.append(("msdi"[op], i, j))
    return path[::-1]


@dataclass
class Result:
    groups: int = 0
    utterances: int = 0
    cues: int = 0
    chars: int = 0
    matches: int = 0
    sub: int = 0
    delete: int = 0
    insert: int = 0
    empty_window: int = 0
    no_match: int = 0
    matched_in_time: int = 0

    def summary(self):
        err = self.sub + self.delete + self.insert
        return dict(
            **asdict(self), errors=err, cer=round(err * 100 / self.chars, 2) if self.chars else None
        )

    def __iadd__(self, item):
        for k, v in asdict(item).items():
            setattr(self, k, getattr(self, k) + v)
        return self


def intersect(s, e, x, y):
    return max(s, x) < min(e, y)


def evaluate(refs, rows):
    refs = [(a, b, normalize(s, True)) for a, b, s in refs if normalize(s, True)]
    rows = [(a, b, normalize(s)) for a, b, s in rows if normalize(s)]
    for a, b, _ in refs + rows:
        if not 0 <= a < b or not math.isfinite(b):
            raise ValueError("Invalid time")
    gold = "".join(s for a, b, s in refs)
    hyp = "".join(s for a, b, s in rows)
    where = [k for k, (_, _, s) in enumerate(refs) for _ in s]
    slot = [k for k, (_, _, s) in enumerate(rows) for _ in s]
    path = edit_path(gold, hyp)
    counts = Counter(op for op, _, _ in path)
    matched = {where[i] for op, i, _ in path if op == "m"}
    anchored = sum(intersect(*refs[where[i]][:2], *rows[slot[j]][:2]) for op, i, j in path if op == "m")
    empty = sum(not any(intersect(a, b, x, y) for x, y, _ in rows) for a, b, _ in refs)
    return Result(
        1,
        len(refs),
        len(rows),
        len(gold),
        counts["m"],
        counts["s"],
        counts["d"],
        counts["i"],
        empty,
        len(refs) - len(matched),
        anchored,
    )


def turn_score(refs, rows, flags):
    if len(flags) != max(0, len(refs) - 1) or not all(type(f) is bool for f in flags):
        raise ValueError("Invalid number or kind of boundaries")
    gold = [normalize(s, True) for _, _, s in refs]
    hyp = [normalize(s) for _, _, s in rows]
    where = [i for i, s in enumerate(gold) for _ in s]
    slot = [i for i, s in enumerate(hyp) for _ in s]
    matches = [Counter() for _ in gold]
    for op, i, j in edit_path("".join(gold), "".join(hyp)):
        if op == "m":
            matches[where[i]][slot[j]] += 1
    summary = dict(changes=sum(flags), missing_side=0, separate=0, mixed=0, mixed_two=0)
    for i, change in enumerate(flags):
        if not change:
            continue
        a, b = matches[i : i + 2]
        if not a or not b:
            summary["missing_side"] += 1
        elif a & b:
            summary["mixed"] += 1
            summary["mixed_two"] += int(max((a & b).values()) >= 2)
        else:
            summary["separate"] += 1
    return summary


def score_set(reference, output):
    total = Result()
    for f in sorted(reference.glob("*.ref")):
        src = json.loads(f.read_text("utf-8"))
        data = json.loads((output / (f.stem + "-original.json")).read_text("utf-8"))
        if not data.get("done"):
            raise ValueError("Incomplete inference")
        part = evaluate(src, data["rows"])
        total += part
        print(f.stem, json.dumps(part.summary()))
        flags = f.with_suffix(".changes")
        if flags.exists():
            print("turns", json.dumps(turn_score(src, data["rows"], json.loads(flags.read_text()))))
    print("total", json.dumps(total.summary()))
    return total


if __name__ == "__main__":
    score_set(*map(Path, sys.argv[1:]))
