"""Optional local Japanese text source. Never substitute a partial scan for audio.

Only explicit, timed Japanese tracks qualify. The ordinary acoustic path and
its cache keys are untouched when no candidate passes the checks. The caller
always retains the option to switch back to the selected audio track.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import stat
import time
import unicodedata

MAX_BYTES = 4 * 1024 * 1024
MAX_CUES = 32000
PROBE_BYTES = 96 * 1024 * 1024
PROBE_SECONDS = 2.5
# Apply these only after demux reports an eligible track on a local disk.
# PyAV reads interleaved video and audio packets even when only subtitles
# are requested. The discovery budget alone cannot cover a feature film.
MAX_SCAN_BYTES = 64 * 1024**3
MAX_SCAN_SECONDS = 180.0
MAX_INDEX_BYTES = 12 * 1024**2
_KANA = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾟ]")
_TITLE = re.compile(
    r"forced|signs?\b|songs?\b|karaoke|commentary|foreign.only|lyrics|titles.only|"
    r"吹替用|看板|強制|歌詞|コメンタリー|注釈|解説|片头|标识|仅外语", re.I
)
_STAMP = r"(\d{1,3}):([0-5]\d):([0-5]\d)[,.](\d{3})"
_TIMING = re.compile(_STAMP + r"\s*-->\s*" + _STAMP, re.ASCII)
_STYLE = re.compile(r"</?(?:b|i|u|s|ruby|rt|font(?:\s+[^<>]{0,200})?)\s*>", re.I)
_ASS = re.compile(r"\{\\[^{}\r\n]{0,256}\}")
_MARKERS = re.compile(r"<[|｜]|[|｜]>|\[/?INST\]|<<SYS>>|〔原文〕|-->|(?:^|\s)#{3,}\s*(?:system|assistant|user)", re.I)


class Unusable(ValueError):
    """An unsupported or suspicious source. Do not display its content as a diagnostic."""


def plain(value):
    if len(value) > 2048 or "\0" in value or re.search(r"\\p[1-9]", value):
        raise Unusable("Unsupported subtitle event")
    value = re.sub(r"<rt>[^<>]*</rt>", "", value, flags=re.I)
    value = _STYLE.sub("", _ASS.sub("", value))
    value = html.unescape(value)
    value = " ".join(value.replace(r"\N", " ").replace(r"\n", " ").replace(r"\h", " ").split())
    if (not value or len(value) > 180 or _MARKERS.search(value)
            or re.search(r"<[^<>]+>|\{\\", value)
            or any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in value)):
        raise Unusable("Invalid subtitle text")
    return value


def seconds(h, m, s, ms):
    return (int(h) * 3600 + int(m) * 60 + int(s)) + int(ms) / 1000


def parse_srt(data):
    if not 0 < len(data) <= MAX_BYTES:
        raise Unusable("Unexpected subtitle file size")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp932")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    rows = []
    for block in re.split(r"\n[ \t]*\n+", text):
        lines = block.strip().splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        match = _TIMING.fullmatch(lines[0].strip()) if len(lines) >= 2 else None
        if not match or len(rows) >= MAX_CUES:
            raise Unusable("Malformed SubRip sequence")
        raw = match.groups()
        rows.append((seconds(*raw[:4]), seconds(*raw[4:]), plain("\n".join(lines[1:]))))
    return rows


@dataclass(frozen=True)
class Track:
    kind: str
    rows: tuple
    stamp: str

    def intervals(self, span, count, duration, revision):
        return Intervals(self.rows, span, count, duration, revision)


def accept(kind, rows, duration):
    if not math.isfinite(duration) or not 0 < duration <= 43200 or not 1 <= len(rows) <= MAX_CUES:
        raise Unusable("Timeline outside supported bounds")
    cues = []
    last_end = coverage = kana = 0
    recent = []
    density = Counter()
    for a, b, t in rows:
        if not math.isfinite(a) or not math.isfinite(b):
            raise Unusable("Bad time")
        a, b = round(a, 3), round(b, 3)
        if not 0 <= a < b <= duration + .25 or b - a > 24 or (cues and a < cues[-1][0]):
            raise Unusable("Times do not fit the selected video")
        b = min(b, duration)
        if b - a < .079:
            raise Unusable("Short or clipped event")
        if cues and a == cues[-1][0] and t == cues[-1][2]:
            if b == cues[-1][1]:
                continue
            # Otherwise two different end times could map to the same
            # clipped (start, slot end, original) key in a single window.
            raise Unusable("Ambiguous simultaneous duplicate")
        recent = [end for end in recent if end > a]
        recent.append(b)
        density[int(a // 18)] += len(t)
        if len(recent) > 2 or density[int(a // 18)] > 580:
            raise Unusable("Too many simultaneous lines")
        if a - last_end > max(45, min(300, duration * .32)):
            raise Unusable("Gaps in the supplied track")
        coverage += max(0., b - max(a, last_end))
        last_end = max(b, last_end)
        kana += bool(_KANA.search(t))
        cues.append((a, b, t))
    # A language tag alone is not enough. Short foreign-language inserts
    # or a list of signs are often labeled as an ordinary Japanese track.
    if (len(cues) < max(1 if duration < 20 else 2, math.ceil(duration / 45))
            or cues[0][0] > max(10, min(180, duration * .32))
            or last_end < max(duration * .65, duration - 600) or coverage < duration * .08
            or kana < len(cues) * .50):
        raise Unusable("Sparse, partial or non-Japanese subtitles")
    blob = json.dumps(cues, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    fingerprint = hashlib.sha256(blob).hexdigest()
    return Track(kind, tuple(cues), "jp-text1-" + kind + "-" + fingerprint)


class Intervals:
    """Use the usual review windows without retiming the imported subtitles."""

    def __init__(self, rows, span, count, duration, revision):
        self._span = span
        self._carry = {}
        self._end = {}
        self._parts = []
        self.rows = rows
        for i in range(count):
            right = (i + 1) * span if i + 1 < count else duration
            self._parts.append([[], "", "", "ja", [i * span, right], revision, [], []])
        for a, b, text in rows:
            i = min(count - 1, int(a // span))
            part = self._parts[i]
            cut = min(part[4][1], b)
            part[0].append([a, cut, text])
            if cut < b:
                # The cache validator requires slot-local end times. Restore
                # precise original ends for both playback and SRT export.
                self._end[(a, cut, text)] = b
                for index in range(i + 1, min(count, math.ceil(b / span))):
                    self._carry.setdefault(index, []).append((i, b))

    def sources(self, saved, *, trusted_order=False):
        """Match a complete SRT to this particular timed source after replay.

        An edited file can have missing lines or different timestamps. Never
        attach a neighbour's speech just because its position in a list fits.
        """
        def key(a, b):
            return round(a, 3), round(b, 3)
        if trusted_order and len(saved) == len(self.rows) and all(
                key(a, b) == key(x, y) for (a, b, _), (x, y, _) in zip(saved, self.rows)):
            return [text for a, b, text in self.rows]
        single = {}
        for a, b, text in self.rows:
            stamp = key(a, b)
            single[stamp] = None if stamp in single else text
        counts = Counter(key(a, b) for a, b, _ in saved)
        return [single.get(key(a, b)) if counts[key(a, b)] == 1 else None for a, b, _ in saved]

    def packet(self, slot):
        return self._parts[slot] if 0 <= slot < len(self._parts) else None

    def finish(self, a, clipped, text):
        return self._end.get((a, clipped, text), clipped)

    def needed(self, now, nominal, ready, pending=()):
        # A seek may land in a long line from one or even two earlier
        # intervals. Fetch every draft spanning the landing before review.
        carry = self._carry.get(nominal, ())
        for earlier, end in carry:
            if now < end and earlier not in ready:
                return earlier
        if nominal in ready:
            for earlier, end in carry:
                if now < end and earlier in pending:
                    return earlier
        return nominal

    def coverage(self, spans, complete, pending=()):
        """Do not release playback across a missing or unreviewed carry.

        Ranges are merged whole slots, possibly beginning with a partial
        draft. For each range only its leading edge can depend on a slot
        outside the range. A cue that spans two edges can start before
        both, so check its actual owner, not just the preceding slot.
        """
        result = []
        for a, b in spans:
            for owner, stop in self._carry.get(int(a // self._span), ()):
                if owner not in complete or owner in pending:
                    a = max(a, stop)
            if a < b:
                result.append([a, b])
        return result

    @staticmethod
    def preview_limits(items, first, last, lo):
        """Never count the middle of a simultaneous event as a clean cut."""
        until = [lo]
        for a, b, _ in items:
            until.append(max(until[-1], b))
        while 0 < first < len(items) and items[first][0] < until[first]:
            first -= 1
        while last < len(items) and items[last][0] < until[last]:
            last += 1
        return first, last, until[first]


def _read_sidecar(file):
    info = file.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or not 0 < info.st_size <= MAX_BYTES):
        raise Unusable("Expected a small, regular file")
    with file.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
        end = os.fstat(f.fileno())
    if len(data) != info.st_size or info.st_mtime_ns != end.st_mtime_ns or not os.path.samestat(info, end):
        raise Unusable("File changed during read")
    return parse_srt(data)


class _Probe:
    """Bound optional container scanning, including reads of skipped media."""

    def __init__(self, file, time_limit, byte_limit):
        self.file = file
        self.deadline = time.monotonic() + time_limit
        self.remaining = byte_limit
        self.exhausted = False
        self.consumed = 0
        self.notify = None

    def extend(self, size, notify):
        self.check()
        if not 0 < size <= MAX_SCAN_BYTES:
            return
        allowance = min(MAX_SCAN_BYTES + PROBE_BYTES, size + max(PROBE_BYTES, size // 8))
        self.remaining = max(self.remaining, allowance - self.consumed)
        now = time.monotonic()
        self.deadline = max(self.deadline, now + min(MAX_SCAN_SECONDS, max(6, size / (32 * 1024**2))))
        self.notify = notify
        self.next_notice = now + .45

    def check(self):
        if self.exhausted or time.monotonic() > self.deadline:
            self.exhausted = True
            raise OSError("Local subtitle scan budget exhausted")

    def read(self, size):
        # Signal EOF to FFmpeg. Raising repeatedly from its IO callback
        # would cause PyAV to drop an earlier exception and print tracebacks.
        # The caller must still reject this partial scan via check().
        if self.exhausted or self.remaining <= 0 or size < 0 or time.monotonic() > self.deadline:
            self.exhausted = True
            return b""
        data = self.file.read(min(self.remaining, size))
        self.remaining -= len(data)
        self.consumed += len(data)
        now = time.monotonic()
        if self.notify is not None and now >= self.next_notice:
            self.next_notice = now + .55
            try:
                self.notify(self.consumed)
            except OSError:
                # A transient status write error must not abort the demux.
                pass
        if now > self.deadline:
            self.exhausted = True
            return b""
        return data

    def tell(self):
        return self.file.tell()

    def seek(self, offset, whence=0):
        self.check()
        return self.file.seek(offset, whence)

    def seekable(self):
        return True

    def readable(self):
        return True


def _eligible(stream):
    meta = stream.metadata
    lang = meta.get("language", "").lower().replace("_", "-").strip()
    if lang not in ("ja", "jpn", "ja-jp"):
        return False
    if stream.disposition.value & (8 | 64):  # commentary, forced
        return False
    if _TITLE.search(meta.get("title", "") + " " + meta.get("handler_name", "")):
        return False
    codec = stream.codec_context
    return codec and codec.name in ("subrip", "srt", "webvtt", "mov_text", "ass", "ssa")


def _body(codec, raw):
    if codec == "mov_text":
        if len(raw) < 2:
            raise Unusable("Invalid timed text")
        size = int.from_bytes(raw[:2], "big")
        if not size:
            return None
        if size + 2 > len(raw):
            raise Unusable("Truncated timed text")
        raw = raw[2:size + 2]
    value = raw.decode("utf-8-sig")
    if codec in ("ass", "ssa"):
        parts = value.split(",", 8)
        if len(parts) != 9 or not parts[0].isdigit():
            raise Unusable("Unsupported ASS event")
        value = parts[-1]
    return plain(value)


def embedded(video, duration, av, *, seconds_limit=PROBE_SECONDS, byte_limit=PROBE_BYTES,
             extend_size=0, notify=None):
    fmt = {".mov": "mov", ".m4v": "mov", ".mp4": "mov", ".mkv": "matroska", ".webm": "matroska"}.get(video.suffix.lower())
    if not fmt:
        return None
    with video.open("rb") as source:
        access = _Probe(source, seconds_limit, byte_limit)
        buffer_size = 256 * 1024 if extend_size else 32768
        options = {"protocol_whitelist": "file"}
        if fmt == "mov":
            # Read packets in file order. Time interleaving may seek for
            # every subtitle and repeatedly read adjacent audio and video.
            # We sort by presentation time after receiving the complete track.
            options["interleaved_read"] = "0"
        with av.open(access, "r", format=fmt, buffer_size=buffer_size, container_options=options) as media:
            choices = [s for s in media.streams.subtitles if _eligible(s)]
            if not choices:
                return None
            if len(choices) > 1:
                choices = [s for s in choices if s.disposition.value & 1]
                if len(choices) != 1:
                    return None
            stream = choices[0]
            if extend_size:
                access.extend(extend_size, notify)
            offset = (media.start_time or 0) / av.time_base
            rows = []
            byte_count = 0
            for pkt in media.demux(stream):
                access.check()
                if not pkt.size:
                    continue
                byte_count += pkt.size
                if pkt.size > 8192 or byte_count > MAX_BYTES or len(rows) >= MAX_CUES:
                    raise Unusable("Oversized text stream")
                value = _body(stream.codec_context.name, bytes(pkt))
                if not value:
                    continue
                if pkt.pts is None or not pkt.duration or pkt.duration < 0:
                    raise Unusable("Missing presentation time")
                a = float(pkt.pts * pkt.time_base) - offset
                b = float((pkt.pts + pkt.duration) * pkt.time_base) - offset
                rows.append((a, b, value))
            access.check()
    rows.sort(key=lambda row: row[0])
    return accept("embedded", rows, duration)


def local_disk(video):
    """Avoid deliberately starting a long scan on UNC paths or mapped shares."""
    if os.name != "nt":
        return True
    if str(video).startswith("\\\\") or not video.anchor:
        return False
    import ctypes
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(video.anchor)) in (2, 3, 6)
    except (OSError, AttributeError):
        return False


def identity(video):
    info = video.stat()
    if not stat.S_ISREG(info.st_mode):
        raise Unusable("Expected local media")
    return (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino)


def index_path(cache, video, stamp, duration):
    # File identity, duration, and four small content samples let a second
    # session reuse a complete scan after the user changes the MT model.
    if cache is None:
        return None
    size = stamp[0]
    digest = hashlib.sha256(repr(("embedded-index-v1", str(video), stamp, duration)).encode())
    with video.open("rb") as media:
        for i in range(4):
            media.seek(i * max(0, size - 16384) // 3)
            digest.update(media.read(16384))
    return Path(cache) / digest.hexdigest()[:16] / "0.json"


def from_index(path, duration):
    if path is None:
        return None
    try:
        before = path.lstat()
        if (not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400
                or not 0 < before.st_size <= MAX_INDEX_BYTES):
            return None
        with path.open("rb") as raw:
            payload = raw.read(MAX_INDEX_BYTES + 1)
        if len(payload) != before.st_size:
            return None
        data = json.loads(payload)
        if not isinstance(data, dict) or data.get("index") != path.parent.name:
            return None
        rows = data["rows"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CUES:
            return None
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                return None
            a, b, text = row
            if (type(a) not in (float, int) or type(b) not in (float, int)
                    or not isinstance(text, str) or plain(html.escape(text, quote=False)) != text):
                return None
        track = accept("embedded", rows, duration)
        if track.stamp != data.get("track"):
            return None
        try:
            os.utime(path, None)
            os.utime(path.parent, None)
        except OSError:
            pass
        return track
    except (KeyError, TypeError, ValueError, OSError, OverflowError, RecursionError):
        return None


def save_index(path, track):
    if path is None or track is None:
        return
    from common import atomic
    try:
        data = dict(index=path.parent.name, track=track.stamp, rows=track.rows)
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(body.encode("utf-8")) > MAX_INDEX_BYTES:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic(path, body)
    except OSError:
        pass  # A full cache or a second instance should not mask a good read.


def choose(video, duration, av, *, cache=None, notify=None):
    """Pick at most one complete source. Fail closed to the existing audio route."""
    video = Path(video)
    for suffix in (".ja.srt", ".jpn.srt", ".ja-JP.srt"):
        try:
            return accept("external", _read_sidecar(video.with_suffix(suffix)), duration)
        except (OSError, ValueError, OverflowError, UnicodeError):
            continue
    if video.suffix.lower() not in (".mov", ".m4v", ".mp4", ".mkv", ".webm"):
        return None
    try:
        stamp = identity(video)
        large = PROBE_BYTES < stamp[0] <= MAX_SCAN_BYTES and local_disk(video)
        dest = index_path(cache, video, stamp, duration) if large else None
        result = from_index(dest, duration)
        if result is not None:
            return result if identity(video) == stamp else None
        result = embedded(video, duration, av, byte_limit=PROBE_BYTES,
                          extend_size=stamp[0] if large else 0, notify=notify)
        if identity(video) != stamp:
            return None
        save_index(dest, result)
        return result
    except (OSError, ValueError, OverflowError, TypeError, AttributeError, RuntimeError):
        return None
