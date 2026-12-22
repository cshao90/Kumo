"""Japanese subtitle processing: independent, bounded observations of the same PCM.

The worker owns no playback state or user media. It returns evidence only.
The thread with the current seek epoch is the only one allowed to commit.
"""

from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import floor, ceil
import threading
import numpy as np

from acoustic import RATE, TurnModel
from agreement import (
    parts,
    reconcile,
    meaningful,
    key,
    noise,
    repeated,
    questionable,
    ratio,
    cut_words as cut_words,
)
from contextual import is_outro
from transducer import Reazon
from haas import Haas

REVISION = "jp-lab-u07"
ADAPTIVE_REVISION = "hushed-4ace503e631e44e3020c"


def grid(origin, end, lo, hi, step, width):
    # Window centres align on the media clock across slot boundaries.
    # A suffix after a seek owns its own left edge.
    first = max(0, floor((lo - width) / step) + 1)
    seen = set()
    for i in range(first, ceil(hi / step)):
        a = max(origin, float(i * step))
        b = min(end, float(i * step) + width)
        if b < end and b - a < min(1.0, width):
            continue
        if b == end:
            a = max(origin, b - width)
        if b - a < 0.24 or b <= lo or a >= hi or (a, b) in seen:
            continue
        seen.add((a, b))
        yield a, b


@dataclass
class View:
    activity: object
    origin: float
    end: float
    vad: object
    readings: list
    witness: tuple = ()
    peaks: tuple = ()
    decoded: bool = False
    confirmations: tuple = ()

    def voice(self, a, b, threshold=0.28):
        left = max(0, floor((a - self.origin) / 0.032))
        right = max(0, ceil((b - self.origin) / 0.032))
        return 0.032 * int(np.count_nonzero(self.vad[left:right] >= threshold))

    def active(self, a, b):
        block = self.activity.frames(a, b)
        if b - a < 0.18 or not len(block):
            return False
        return self.voice(a, b, 0.26) >= 0.096 or np.count_nonzero(block[:, 0] > 0.65) >= 16

    def add(self, engine, tokens, a, b):
        self.readings.extend(parts(engine, tokens, a, b))

    def add_sense(self, tokens, tags, start, end):
        if "<|ja|>" not in tags or "<|Speech|>" not in tags:
            return
        raw = [(round(start + t, 3), s, p) for t, s, p in tokens]
        self.add("sense", raw, start, end)


def audio_slice(data, origin, a, b):
    return data[max(0, round((a - origin) * RATE)) : max(0, round((b - origin) * RATE))]


def disputed(rows, reading):
    if not meaningful(reading.text) or len(reading.k) < 2:
        return False
    if reading.score < 0.53:
        return False
    near = [
        (a, b, t) for a, b, t in rows if a < reading.t1 + 0.18 and b > reading.t0 - 0.18 and not noise(t)
    ]
    known = "".join(key(t) for _, _, t in near)
    return not (reading.k in known or ratio(reading.k, known) > 0.88)


def questions(view, rows, lo, hi):
    """Choose small listening windows. Never retry an entire clean scene."""
    suspects = [(r.t0, r.t1) for r in view.readings if r.engine != "sense" and disputed(rows, r)]
    spans = []
    for i, (a, b, t) in enumerate(rows):
        if repeated(rows, i) or noise(t) and b - a > 0.7:
            spans.append((a, b))
    for a, b in grid(view.origin, view.end, lo, hi, 2, 3.2):
        if not view.active(a, b):
            continue
        check_again = any(x < b and y > a for x, y in spans)
        if check_again or any(x < b and y > a for x, y in suspects):
            yield round(max(view.origin, a - 0.18), 5), round(min(view.end, b + 0.26), 5), check_again


def normalise_levels(samples):
    """Smooth 20 ms envelopes for a second, independent input view.

    Do not touch the source signal, or trust a quiet noise floor as speech.
    """
    n = len(samples)
    if n < 320:
        return samples.copy()
    starts = np.arange(0, n, 320)
    peaks = np.maximum.reduceat(np.abs(samples), starts)
    floor = max(1.0e-5, float(np.quantile(peaks, 0.08)))
    smooth = np.pad(np.square(peaks), 4, mode="edge")
    envelope = np.sqrt(np.lib.stride_tricks.sliding_window_view(smooth, 9).mean(-1))
    gain = (0.22 / np.maximum(envelope, 1.0e-5)).clip(0.15, 7.0)
    gain = np.where(envelope < max(0.0004, 0.8 * floor), 1.0, gain)
    return (samples * np.interp(np.arange(n), starts + 160, gain)).clip(-0.99, 0.99).astype("f")


def second_look(view, rows, lo, hi):
    """Pool disputed cues and *voiced* coverage holes on the same clock.

    Normal dialogue does not require a continuous second pass. Adjacent
    holes share a window. Both activity detectors must support a gap.
    """
    points = []
    prior = lo
    for a, b, t in sorted(rows) + [[hi, hi, ""]]:
        if a - prior >= 0.56:
            # Keep the test local even for a long music-only scene.
            for start in np.arange(prior, a - 0.43, 2.5):
                stop = min(start + 2.5, a)
                voiced = view.voice(start, stop, 0.37)
                active, overlap, _, _ = view.activity.stats(start, stop)
                if active >= 0.62 and voiced >= max(0.24, 0.40 * (stop - start)):
                    points.append((float(start), float(stop)))
        prior = max(prior, b)
        if t and questionable([a, b, t], view.readings, view.activity):
            points.append((a, b))
    if not points:
        return
    last_end = -1.0
    # Medium windows leave phonetic context around short replies.
    for a, b in grid(view.origin, view.end, lo, hi, 4, 6.0):
        if not any(x < b - 0.14 and y > a + 0.14 and (x + y) / 2 >= last_end - 0.30 for x, y in points):
            continue
        if b - a < 0.6 or b - last_end < 0.42:
            continue
        last_end = b
        yield a, b


class Pipeline:
    """One optional set of CPU weights per playback. No new GPU reservation."""

    def __init__(self, models, workers=0, adaptive=False):
        self.models = models
        self.lock = threading.Lock()
        self.detector = self.independent = self.quick = None
        self.adaptive = adaptive
        self.threads = 2 if workers else 1
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="KumoAudio") if workers else None

    def close(self):
        if self.pool:
            self.pool.shutdown(wait=True, cancel_futures=True)

    def prepare(self, check):
        with self.lock:
            if self.independent is not None:
                return
            from lab_models import verify

            check()
            verify(self.models)
            check()
            detector = TurnModel(self.models / "turns" / "onnx" / "model.onnx", 1)
            check()
            independent = Reazon(self.models / "reazon", 1)
            self.detector, self.independent = detector, independent

    def prepare_quick(self, check):
        with self.lock:
            if self.quick is not None:
                return
            from lab_models import verify, ADAPTIVE, HAAS_HOME

            check()
            verify(self.models, ADAPTIVE)
            check()
            self.quick = Haas(self.models / HAAS_HOME, self.threads)
            check()

    def _base(self, data, origin, check):
        from faster_whisper.vad import get_vad_model

        check()
        if len(data) < 400 or np.max(np.abs(data)) <= 0.0005:
            return None
        self.prepare(check)
        check()
        vad = get_vad_model()(np.pad(data, (0, (-len(data)) % 512)))
        activity = self.detector.map(data, origin, check)
        end = origin + len(data) / RATE
        return View(activity, origin, end, np.asarray(vad).reshape(-1), [])

    def screen(self, data, origin, lo, hi, check, sense, clean):
        """An optional whole-window shortcut. Never commit a partial transcript."""
        from routing import screen, eligible

        view = self._base(data, origin, check)
        if view is None or not eligible(view, lo, hi):
            return view, [], None
        check()
        observation = sense()
        if not observation:
            return view, [], None
        tokens, tags, start, _ = observation
        if not (
            "<|ja|>" in tags
            and "<|Speech|>" in tags
            and sum(lo <= start + t < hi and p >= 0.50 for t, _, p in tokens) >= 2
        ):
            return view, observation, None
        check()
        self.prepare_quick(check)
        check()
        primary = self.quick.decode(audio_slice(data, origin, lo, hi), 0.0, check)
        check()
        view.peaks = tuple((round(lo + t - 0.16, 3), s, p) for t, s, p in primary)
        view.decoded = True
        decision = screen(primary, observation, lo, hi, view, clean)
        if decision.phrases and not decision.accepted:
            # A refused window cannot add a new line or vote on general
            # spelling changes. Keep its original (pre-CTC) clock independent.
            view.witness = tuple(parts("haas", view.peaks, lo, hi))
        return view, observation, decision

    def _observe(self, data, origin, lo, hi, check, view=None):
        if view is None:
            view = self._base(data, origin, check)
        if view is None:
            return
        for a, b in grid(origin, view.end, lo, hi, 4, 6.0):
            check()
            if not view.active(a, b):
                continue
            window = audio_slice(data, origin, a, b)
            view.add("reazon", self.independent.decode(window, a, check), a, b)
        # Simultaneous speech vetoes early acceptance. Still allow a separate
        # *later* observation to attest isolated turns elsewhere in the slot.
        if self.adaptive and not view.decoded and view.voice(lo, hi, 0.36) > 0.32:
            from utterances import islands

            if any(islands(view, lo, hi)) or (
                view.voice(lo, hi, 0.36) >= 1.2 and view.activity.stats(lo, hi)[0] >= 0.30
            ):
                check()
                self.prepare_quick(check)
                check()
                primary = self.quick.decode(audio_slice(data, origin, lo, hi), 0.0, check)
                view.peaks = tuple((round(lo + t - 0.16, 3), s, p) for t, s, p in primary)
                view.decoded = True
        check()
        return view

    def launch(self, data, origin, lo, hi, check, view=None):
        if self.pool is None:
            return None if view is None else self._serial(view, data, origin, lo, hi, check)
        if view is None:
            return self.pool.submit(self._observe, data, origin, lo, hi, check)
        return self.pool.submit(self._observe, data, origin, lo, hi, check, view)

    def _serial(self, view, data, origin, lo, hi, check):
        # Synchronous when resources are limited. Reuse the acoustic pass.
        from concurrent.futures import Future

        task = Future()
        task.set_result(self._observe(data, origin, lo, hi, check, view))
        return task

    def finish(
        self,
        task,
        data,
        origin,
        lo,
        hi,
        rows,
        sense,
        first,
        check,
        clean,
        source=None,
        level=None,
        edges=(),
        early=None,
    ):
        check()
        view = task.result() if task is not None else self._observe(data, origin, lo, hi, check)
        if view is None:
            return rows, []
        if first:
            view.add_sense(*first)
            points, tags, when, _ = first
            if "<|ja|>" in tags and ("<|Speech|>" in tags or "<|BGM|>" in tags):
                view.confirmations = tuple((round(when + t, 3), w, p) for t, w, p in points)
        if early:
            early(view)
        for a, b, recheck in questions(view, rows, lo, hi):
            check()
            snippet = audio_slice(data, origin, a, b)
            if len(snippet) < 400:
                continue
            if recheck:
                view.add("reazon", self.independent.decode(snippet, a, check), a, b)
            check()
            view.add_sense(*sense.decode(snippet), a, b)
        check()
        # Keep these calls separate from the primary gain curve. Both
        # observations still belong to their original decoder families.
        for a, b in second_look(view, [list(x) for x in rows], lo, hi):
            check()
            from harmonic import suppress

            basic = audio_slice(source if source is not None else data, origin, a, b)
            snippet = suppress(basic)
            if level:
                snippet = level(snippet)
            check()
            view.add("reazon", self.independent.decode(snippet, a, check), a, b)
            check()
            view.add_sense(*sense.decode(snippet), a, b)
        check()
        if self.adaptive and view.decoded and self.quick is not None:
            from utterances import regional

            view.readings.extend(regional(view, rows, lo, hi, data, self.quick, check))
        chosen, edits = reconcile(
            rows,
            view.readings,
            lo,
            hi,
            view.activity,
            view.voice,
            clean,
            allow=lambda r: not is_outro(r[2]),
            edges=edges,
            witness=view.witness,
        )
        from utterances import audition
        from phrasing import assemble, unmask

        chosen, aligned = assemble(view, chosen, lo, hi, clean)
        edits.extend(aligned)
        if self.adaptive and view.peaks and self.quick is not None:
            chosen, repairs = unmask(view, chosen, lo, hi, data, self.quick, sense, check, clean, level)
            edits.extend(repairs)
        chosen, supplementary = audition(view, chosen, lo, hi, data, self.independent, sense, check, clean)
        edits.extend(supplementary)
        if self.adaptive and view.peaks and view.confirmations:
            from interjections import separate

            chosen, crossed = separate(
                view, chosen, lo, hi, data, self.independent, sense, self.quick, check, clean
            )
            edits.extend(crossed)
        if self.adaptive:
            from hushed import recover
            from lowvoice import repairs as soft_repairs
            chosen, extra = soft_repairs(view,chosen)
            edits.extend(extra)
            def assistant():
                self.prepare_quick(check)
                return self.quick
            chosen,extra = recover(view,chosen,lo,hi,data,self.independent,sense,assistant,check,clean)
            edits.extend(extra)
        # Track only timings and event types, never save additional audio,
        # speaker embeddings, alternate transcripts or diagnostic prompts.
        for row in chosen:
            if questionable(row, view.readings, view.activity):
                edits.append(("disputed", row[0], row[1]))
        edits.extend(weak_regions(chosen, view, lo, hi))
        if self.adaptive:
            from hushed import uncaptioned
            edits.extend(uncaptioned(view,chosen,edits,lo,hi))
        for t in view.activity.changes(lo, hi):
            edits.append(("change", round(t, 3), round(t, 3)))
        for turn in view.activity.runs(channel=-1):
            a = max(turn.start, lo)
            b = min(turn.end, hi)
            if b - a > 0.26:
                edits.append(("overlap", round(a, 3), round(b, 3)))
        for previous, row in zip(chosen, chosen[1:]):
            b, c = previous[1], row[0]
            if not visible_bridge(previous, row, view.readings):
                continue
            if view.activity.changes(b - 0.25, c + 0.25):
                continue
            active, overlap, _, _ = view.activity.stats(b - 0.20, c + 0.20)
            if active >= 0.58 and overlap <= 0.20:
                edits.append(("join", b, c))
        check()
        return chosen, edits


def visible_bridge(lhs, rhs, readings):
    """Find a recognizer phrase spanning a grammatically incomplete cut."""
    import re

    a, b, first = lhs[:3]
    c, d, second = rhs[:3]
    x, y = key(first), key(second)
    if (
        not 0 <= round(c - b, 3) <= 0.20
        or d - a > 7.2
        or len(x + y) > 40
        or min(len(x), len(y)) < 2
        or not meaningful(first)
        or not meaningful(second)
    ):
        return False
    if re.search(r"[!?。！？「」]", first) or re.match(r"^(はい|うん|いいえ|いや|私|僕|俺|あの|えっと)", y):
        return False
    if not (
        re.search(r"(?:を|だと|のに|による|について|のために|として|という|ための|ていると|なければ)$", x)
        or x.endswith(("く", "に"))
        and y.startswith(("なる", "なり", "なった", "なって", "しよう", "したい"))
        or y.startswith(("っている", "っていた", "ってる", "てください", "なかった", "ませんでした"))
    ):
        return False
    border = x[-min(3, len(x)) :] + y[:3]
    for r in readings:
        if r.score < 0.72 or r.k.count(border) != 1:
            continue
        if not r.t0 < b + 0.15 or r.t1 < c - 0.15:
            continue
        pos = r.k.index(border) + min(3, len(x))
        points = [pt for pt in r.units for _ in key(pt.text)]
        if not 0 < pos < len(points):
            continue
        u, v = points[pos - 1 : pos + 1]
        if (
            u.anchored
            and v.anchored
            and min(u.p, v.p) >= 0.57
            and abs(u.t - b) < 0.48
            and abs(v.t - c) < 0.48
            and v.t - u.t <= 0.35
        ):
            return True
    return False


def joinable(cues, events):
    """Merge only attested bridge events and no more than two original cues."""
    proposal = {(a, b) for action, a, b in events if action == "join"}
    merged = []
    i = 0
    while i < len(cues):
        left = cues[i]
        if i + 1 < len(cues):
            right = cues[i + 1]
            if (
                (left[1], right[0]) in proposal
                and 0 <= right[0] - left[1] <= 0.201
                and right[1] - left[0] <= 7.2
                and len(left[2] + right[2]) <= 42
                and not uncertain(left, events)
                and not uncertain(right, events)
            ):
                merged.append([left[0], right[1], left[2] + right[2]])
                i += 2
                continue
        merged.append(left)
        i += 1
    return merged


def clauses(rows, events, join):
    """Restore unfinished clauses only within an uninterrupted turn.

    The translator can still see the previous and next question or answer.
    Never weld their text onto another speaker's line.
    """
    if not rows:
        return []
    boundaries = [a for reason, a, b in events if reason == "change"]
    blocked = [(a, b) for reason, a, b in events if reason in ("overlap", "disputed", "weak", "aside")]
    groups = [[rows[0]]]
    for prev, row in zip(rows, rows[1:]):
        end, start = prev[1], row[0]
        left, right = min(end, start) - 0.15, max(end, start) + 0.15
        if any(left <= t <= right for t in boundaries) or any(a < right and b > left for a, b in blocked):
            groups.append([])
        groups[-1].append(row)
    return [line for group in groups for line in join(joinable(group, events))]


class Preview(tuple):
    """A five-field seek preview with a private snapshot of timing hints."""

    def __new__(cls, suffix, events):
        obj = super().__new__(cls, suffix)
        obj.events = tuple(tuple(row) for row in events)
        return obj


def hints(data):
    if not data:
        return ()
    if len(data) == 8:
        return data[7]
    return getattr(data, "events", ())


def uncertain(row, events):
    return any(reason in ("disputed", "aside") and row[0] < b and row[1] > a for reason, a, b in events)


def uncertain_gap(events, left, right):
    return any(name == "weak" and left < b and a < right for name, a, b in events)


def trusted_context(rows, events, step, edge=None):
    """Preserve nearby turns but stop at an unreliable transcript.

    Never bridge over an unknown turn: that would turn two unrelated
    neighbours into a question and answer.
    """
    if not events:
        return rows
    for i in range(len(rows) - 1, -1, -1) if step < 0 else range(len(rows)):
        row = rows[i]
        blocked = edge is not None and (
            uncertain_gap(events, row[1], edge) if step < 0 else uncertain_gap(events, edge, row[0])
        )
        if blocked or uncertain(row, events):
            return rows[i + 1 :] if step < 0 else rows[:i]
        edge = row[0] if step < 0 else row[1]
    return rows


def partitions(rows, events):
    """Half-open blocks for both first-pass translation and rereading."""
    if not rows:
        return
    start = 0
    for i, r in enumerate(rows):
        if i and (
            r[0] - rows[i - 1][1] > 4
            or uncertain(r, events)
            or uncertain(rows[i - 1], events)
            or uncertain_gap(events, rows[i - 1][1], r[0])
        ):
            yield start, i
            start = i
    yield start, len(rows)


def isolated_review(method, rows, lang, previous, following, terms, target, interrupt, events):
    """Respect the same boundaries as the draft and commit atomically.

    A malformed or cancelled block cannot partially rewrite the batch.
    Return just the aligned translations. No text enters the evidence log.
    """
    before = trusted_context(previous, events, -1, rows[0][0] if rows else None)
    after = trusted_context(following, events, 1, rows[-1][1] if rows else None)
    values = []
    for left, right in partitions(rows, events):
        block = rows[left:right]
        p = before if left == 0 and not uncertain(rows[left], events) else []
        f = after if right == len(rows) and not uncertain(rows[right - 1], events) else []
        if interrupt():
            from contextual import Jumped

            raise Jumped()
        result, status = method(block, lang, p, f, terms, target, interrupt)
        if status != "reviewed":
            return [], status
        if not isinstance(result, list) or len(result) != len(block):
            return [], "fallback"
        values.extend(result)
    return values, "reviewed"


def confirmed(row, view):
    """Predicate for early playback. Stricter than the final transcript.

    Only a complete, already intelligible cue may be offered, never a new
    gap, repair or candidate. The primary decoder AND a separate reading
    must agree at the current location. The feature does not initiate ASR.
    """
    from agreement import focus

    a, b, text = row[:3]
    raw = key(text)
    if (
        not 2 <= len(raw) <= 30
        or not meaningful(text)
        or b - a < 0.30
        or b - a > 4.8
        or raw.endswith(("は", "を", "が", "に", "で", "けど", "っていう", "じゃ", "と", "っ"))
    ):
        return False
    if view is None or view.voice(a, b, 0.36) < 0.16:
        return False
    active, overlap, _, _ = view.activity.stats(a, b)
    if overlap > 0.23 or active < 0.56 or view.activity.changes(a + 0.08, b - 0.08):
        return False
    for r in view.readings:
        if r.engine not in ("reazon", "sense") or r.t1 < a - 0.10 or r.t0 > b + 0.10:
            continue
        nearby = focus(r, a, b, 0.19)
        if not nearby or nearby.score < 0.73 or nearby.k.count(raw) != 1:
            continue
        start = nearby.k.index(raw)
        units = [u for u in nearby.units for _ in key(u.text)][start : start + len(raw)]
        if len(units) != len(raw) or sum(u.anchored for u in units) < max(2, len(raw) - 2):
            continue
        if len(units) < 4 and (nearby.k != raw or min(u.p for u in units) < 0.73):
            continue
        if units[0].t - a > 0.64 or b - units[-1].t > 0.70:
            continue
        if nearby.k != raw:
            from agreement import fragile

            if fragile(nearby.k) != fragile(raw):
                continue
            if len(nearby.k) - len(raw) > 2:
                continue
        return True
    return False


def prompt_preview(rows, view, now, clean):
    """One preview at the cursor while retries continue on the ASR thread.

    Carry context only from the same uninterrupted interval. Ignore trailing
    fragments at cut points, and do not start a second speculative job.
    """
    if view is None:
        return
    for i, row in enumerate(rows):
        a, b, t = row[:3]
        if b <= now + 0.18:
            continue
        if a > now + 4 or (a + 0.16 < now and b - now < 0.45):
            return
        if (
            clean(t) != t
            or repeated(rows, i)
            or not confirmed(row, view)
            or (i and rows[i - 1][1] > a)
            or (i + 1 < len(rows) and b > rows[i + 1][0])
        ):
            return
        before = after = ""
        if i and a - rows[i - 1][1] <= 3 and confirmed(rows[i - 1], view):
            before = rows[i - 1][2]
        if i + 1 < len(rows) and rows[i + 1][0] - b <= 3 and confirmed(rows[i + 1], view):
            after = rows[i + 1][2]
        return FirstCue(([list(row)], before, after, "ja", (a, b)), ())


class FirstCue(Preview):
    """Never inserted into the play queue, completed cache or export."""


# Small, source-time-only records for the optional local listening panel.
# The model disagreement is not a calibrated probability of error.
_FLAGS = {
    "disputed": 1,
    "weak": 2,
    "fill": 3,
    "loop": 3,
    "word": 4,
    "reread": 4,
    "turn": 5,
    "onset": 6,
    "overlap": 7,
    "aside": 8,
    "unheard": 9,
}


def weak_regions(rows, view, lo, hi):
    """Find supported but undeciphered speech without creating subtitles.

    Demand both detectors and distinct time-localized lexical observations.
    Keep overlapping noise and empty vocals from becoming automatic text.
    """
    cursor = lo
    runs = view.activity.runs(threshold=0.60, gap=0.10, minimum=0.44)
    for a, b, *_ in sorted(rows) + [[hi, hi, ""]]:
        end = min(a, hi)
        if end - cursor >= 0.72:
            for run in runs:
                x, y = max(cursor, run.start), min(end, run.end)
                if y - x < 0.54 or view.voice(x, y, 0.42) < max(0.30, (y - x) * 0.42):
                    continue
                candidates = []
                for r in view.readings:
                    if r.t1 < x or r.t0 > y:
                        continue
                    local = [pt for pt in r.units if x <= pt.t < y and pt.anchored and pt.p >= 0.55]
                    if len(local) < 2 or local[-1].t - local[0].t < 0.09:
                        continue
                    text = "".join(u.text for u in local)
                    if not meaningful(text) or len(set(key(text))) < 2:
                        continue
                    candidates.append((r.engine, local[0].t, local[-1].t))
                if any(
                    p != q and min(d, f) - max(c, e) >= -0.10
                    for p, c, d in candidates
                    for q, e, f in candidates
                ):
                    yield "weak", round(x, 3), round(y, 3)
        cursor = max(cursor, b)


def checkpoints(events):
    # Omit trivial overlap blips. A point is just [start, end, kind].
    return sorted(
        {
            (a, b, _FLAGS[name])
            for name, a, b in events
            if name in _FLAGS and b > a and (name != "overlap" or b - a >= 0.65)
        }
    )


def draft_limits(items, pivot, end, lo, events):
    """Do not send a short reply without its principal cue after a seek.

    The leading pair may be published before the rest of this window. If
    the nominal endpoint cuts a nested pair, include the complete pair.
    """
    if not events or not any(name == "aside" for name, _, _ in events):
        return pivot, end, lo if not pivot else max(lo, items[pivot - 1][1])
    while 0 < pivot < len(items) and items[pivot - 1][1] > items[pivot][0]:
        pivot -= 1
    while 0 < end < len(items) and items[end - 1][1] > items[end][0]:
        end += 1
    return pivot, end, max([lo] + [r[1] for r in items[:pivot]])


def live_part(start, stop, rows, lang, events):
    """Carry visible reply marks and guard uncertain turns before commit."""
    times = {(r[0], r[1]) for r in rows}
    visible = []
    for a, b, k in checkpoints(events):
        if k == 8 and (a, b) in times:
            visible.append((a, b, k))
        elif k in (1, 2) and min(b, stop) > max(a, start):
            visible.append((max(a, start), min(b, stop), k))
    return dict(limits=[start, stop], rows=rows, lang=lang, listen=visible)


def safe_points(data, lo, hi, cap=256):
    """The local cache is editable. Ignore corrupt metadata independently."""
    from math import isfinite

    if not isinstance(data, (list, tuple)) or len(data) > cap:
        return []
    result = []
    for item in data:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            return []
        a, b, k = item
        if not (
            type(k) is int
            and 1 <= k <= 9
            and all(type(v) in (int, float) and abs(v) <= 1.0e9 and isfinite(v) for v in (a, b))
            and lo - 0.001 <= a < b <= hi + 0.001
            and a >= 0
        ):
            return []
        result.append((a, b, k))
    return sorted(set(result))


def for_translation(events):
    # A listening hint is not a caption or a decision to discard context.
    if not any(event[0] == "unheard" for event in events):
        return events
    return [event for event in events if event[0] != "unheard"]


def context_guards(part, record):
    """Keep the same uncertainty boundaries after cache-only recovery."""
    lo, hi = part["limits"]
    if record and tuple(record[4]) == (lo, hi):
        supported = for_translation(hints(record))
        if supported:
            return supported
    names = {1: "disputed", 2: "weak", 8: "aside"}
    points = safe_points(part.get("listen", ()), lo, hi)
    return [(names[k], a, b) for a, b, k in points if k in names]


def collect(parts):
    # Bound the additional IPC output even for extremely long recordings.
    return sorted({item for part in parts.values() for item in part.get("listen", ())})[:8192]


def saved_points(folder, dest, total, *, metadata=None):
    from common import export_metadata
    if metadata is None:
        metadata = export_metadata(folder, dest)
    return safe_points(metadata.get("listen"), 0.0, total, 8192)


def original_points(speech, rows, total, count, load):
    """Recover marks for an original SRT written alongside a translation.

    The translation folder has a different key. Compare the entire original
    export against the existing, track-specific ASR cache before attaching
    any mark. No extra files, translated slots or model loads are needed.
    """
    if not speech.is_dir() or not rows or count <= 0:
        return []
    offset = 0
    result = set()
    for index in range(count):
        part = load(speech / f"{index}.asr", total)
        if not part:
            return []
        for a, b, line in part[0]:
            if offset >= len(rows):
                return []
            x, y, shown = rows[offset]
            if abs(x - round(a * 1000) / 1000) > 0.00001 or abs(y - round(b * 1000) / 1000) > 0.00001:
                return []
            if line.strip() != shown.strip():
                return []
            offset += 1
        result.update(checkpoints(hints(part)))
    return sorted(result)[:8192] if offset == len(rows) else []
