#!/usr/bin/env python3
"""Free listening with TinyASR: build the engine, locate spans in the audio, judge one error,
and build the machine timeline. No hint words are given to the model.

Engine ported from cells 1 and 4 of training/asr-burmese/AON_TinyASR_Chant_Recovery.ipynb.
numpy is needed only to run the real engine.

  python tinyasr_check.py --build DIR
  python tinyasr_check.py --smoke DIR
"""
import argparse
import bisect
import gzip
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unicodedata

from aon_batch_text_review import Block
from draft_rules import MY_RUN

REV = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
SOURCE = "https://github.com/dkaraush/tinyasr"
SR = 16000
PAD, MAX_CLIP, MAX_CLIPS, MIN_CLIP = 8.0, 30.0, 3, 0.5
MATCH = 0.15  # provisional threshold, not yet calibrated against human listening
NEAR = 20  # characters: an anchor this close to both ends of a unit makes its time NEO_CHU
OLD_VAD = "let (vad_on, vad_off) = (self.m.asr.vad_on, self.m.asr.vad_off);"
NEW_VAD = ('let env = |k: &str, d: f32| std::env::var(k).ok().and_then(|v| v.parse().ok()).unwrap_or(d);\n'
           '        let (vad_on, vad_off) = (env("TINYASR_VAD_ON", self.m.asr.vad_on), env("TINYASR_VAD_OFF", self.m.asr.vad_off));')


def build_engine(directory):
    """Build the pinned TinyASR and return transcribe(pcm_f32le_bytes, open_vad) -> words."""
    repo = Path(directory).resolve() / "tinyasr"
    sh = lambda *a, cwd=None: subprocess.run(a, cwd=cwd, check=True)
    if not shutil.which("cargo"):
        raise Block("Rust (cargo) is not installed")
    if not repo.exists():
        sh("git", "clone", "-q", SOURCE, str(repo))
        sh("git", "checkout", "-q", REV, cwd=repo)
    if subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip() != REV:
        raise Block("TinyASR checkout is not the pinned revision")
    source = repo / "src/file.rs"
    text = source.read_text()
    if OLD_VAD in text:
        source.write_text(text.replace(OLD_VAD, NEW_VAD))
    if "TINYASR_VAD_ON" not in source.read_text():
        raise Block("TinyASR VAD patch did not apply")
    sh("cargo", "rustc", "--release", "--features", "c-api", "--crate-type", "cdylib", cwd=repo)
    for name in ("my.tzf", "silero_vad.onnx"):
        (repo / name).write_bytes(gzip.decompress((repo / "models" / (name + ".gz")).read_bytes()))
    return load_engine(repo)


def load_engine(repo):
    import ctypes as C
    import numpy as np
    L, libc, P = C.CDLL(str(repo / "target/release/libtinyasr.so")), C.CDLL(None), C.c_void_p
    libc.setenv.argtypes = [C.c_char_p, C.c_char_p, C.c_int]
    libc.unsetenv.argtypes = [C.c_char_p]
    L.tinyasr_load_file.restype = P
    L.tinyasr_load_file.argtypes = [C.c_char_p, C.c_char_p, C.c_char_p, C.c_size_t]
    L.tinyasr_file_new.restype = P
    L.tinyasr_file_new.argtypes = [P, C.c_char_p, C.c_uint32, C.c_char_p, C.c_size_t]
    L.tinyasr_file_push.argtypes = [P, C.POINTER(C.c_float), C.c_size_t]
    L.tinyasr_file_finish.argtypes = [P]
    L.tinyasr_file_free.argtypes = [P]
    L.tinyasr_file_next.restype = C.c_char_p
    L.tinyasr_file_next.argtypes = [P]
    err = C.create_string_buffer(512)
    model = L.tinyasr_load_file(str(repo / "my.tzf").encode(), str(repo / "silero_vad.onnx").encode(), err, 512)
    if not model:
        raise Block("TinyASR model did not load")

    def transcribe(pcm, open_vad=False):
        for name in (b"TINYASR_VAD_ON", b"TINYASR_VAD_OFF"):
            libc.setenv(name, b"0", 1) if open_vad else libc.unsetenv(name)
        x = np.ascontiguousarray(np.frombuffer(pcm, dtype=np.float32))
        f = L.tinyasr_file_new(model, b"my", 4, err, 512)
        if not f:
            raise Block("TinyASR could not start a file")
        words = []

        def drain():
            while (j := L.tinyasr_file_next(f)) is not None:
                words.extend(json.loads(j))

        L.tinyasr_file_push(f, x.ctypes.data_as(C.POINTER(C.c_float)), len(x))
        drain()
        L.tinyasr_file_finish(f)
        drain()
        L.tinyasr_file_free(f)
        return words

    return transcribe


def decode(audio, a, b):
    """Only [a, b] of the audio, as 16 kHz mono float32 bytes."""
    try:
        return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(audio), "-ss", str(a), "-t", str(b - a),
                               "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError):
        raise Block("cannot cut the audio to the allowed range") from None


def norm(text):
    """Burmese letters, marks and digits only, plus each kept character's place in the NFC text."""
    chars, places = [], []
    for i, c in enumerate(unicodedata.normalize("NFC", text)):
        if MY_RUN.match(c) and unicodedata.category(c)[0] in "LMN":
            chars.append(c)
            places.append(i)
    return "".join(chars), places


def unique_grams(text, n):
    seen = {}
    for i in range(len(text) - n + 1):
        g = text[i:i + n]
        seen[g] = None if g in seen else i
    return {g: i for g, i in seen.items() if i is not None}


def longest_chain(pairs):
    """Longest strictly increasing chain in both coordinates."""
    pairs = sorted(pairs, key=lambda p: (p[0], -p[1]))
    tails, ends, back = [], [], []
    for i, (_, y) in enumerate(pairs):
        k = bisect.bisect_left(tails, y)
        back.append(ends[k - 1] if k else None)
        tails[k:k + 1] = [y]
        ends[k:k + 1] = [i]
    chain, i = [], ends[-1] if ends else None
    while i is not None:
        chain.append(pairs[i])
        i = back[i]
    return chain[::-1]


def locate(spans_raw, words):
    """Where each span is in the audio. words: [{"text", "start", "end"}] in time order."""
    layout, parts, total = {}, [], 0
    for sid, raw in spans_raw.items():
        text, places = norm(raw)
        layout[sid] = {"offset": total, "text": text, "places": places, "raw": unicodedata.normalize("NFC", raw)}
        parts.append(text)
        total += len(text)
    whole = "".join(parts)
    asr, starts, ends = [], [], []
    for w in words:
        text = norm(w["text"])[0]
        step = (w["end"] - w["start"]) / max(len(text), 1)
        for i, c in enumerate(text):
            asr.append(c)
            starts.append(w["start"] + step * i)
            ends.append(w["start"] + step * (i + 1))
    asr = "".join(asr)
    best = None
    for n in (8, 6):
        theirs = unique_grams(asr, n)
        inside = {s["offset"] + i for s in layout.values() for i in range(len(s["text"]) - n + 1)}
        chain = longest_chain([(i, theirs[g]) for g, i in unique_grams(whole, n).items() if g in theirs and i in inside])
        spans = {}
        for sid, s in layout.items():
            own = [(x, y) for x, y in chain if s["offset"] <= x < s["offset"] + len(s["text"])]
            spans[sid] = {"start": starts[own[0][1]], "end": ends[own[-1][1] + n - 1]} if len(own) >= 3 else "NOT_LOCATED"
        found = sum(v != "NOT_LOCATED" for v in spans.values())
        if best is None or found > best[0]:
            best = (found, {"spans": spans, "layout": layout, "anchors": [(x, starts[y]) for x, y in chain], "n": n})
        if found == len(layout):
            break
    return best[1]


def between(points, value):
    """Linear map through (from, to) anchor points, extended at the rate of the nearest anchors."""
    i = bisect.bisect_left([p[0] for p in points], value)
    if 0 < i < len(points):
        (x0, y0), (x1, y1) = points[i - 1], points[i]
        return y0 + (y1 - y0) * (value - x0) / (x1 - x0) if x1 != x0 else y0
    (x0, y0), (x1, y1) = (points[0], points[:20][-1]) if i == 0 else (points[-20:][0], points[-1])
    rate = (y1 - y0) / (x1 - x0) if x1 != x0 else 0
    x, y = points[0] if i == 0 else points[-1]
    return y + (value - x) * rate


def distance(a, b):
    """Edit distance divided by the longer length."""
    if not a or not b:
        return 1.0
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1] / max(len(a), len(b))


def own_anchors(located, sid):
    """This span's (position, time) anchors only, so nothing is interpolated across a gap or a held span."""
    layout = located["layout"][sid]
    return [(x, t) for x, t in located["anchors"] if layout["offset"] <= x < layout["offset"] + len(layout["text"])]


def plan_clips(words, span, layout, anchors, ranges):
    """Clips of +-8 s around each evidence word, never outside one range or the span's own area."""
    clips = []
    for word in words:
        target = norm(word)[0]
        at = layout["text"].find(target)
        if not target or at < 0:
            continue
        t0 = between(anchors, layout["offset"] + at)
        t1 = between(anchors, layout["offset"] + at + len(target))
        mid = (t0 + t1) / 2
        area = next(((max(a, span["start"]), min(b, span["end"])) for a, b in ranges if a <= mid <= b), None)
        if area is None or not span["start"] <= mid <= span["end"]:
            continue
        a = math.ceil(max(area[0], t0 - PAD) * 1000) / 1000
        b = math.floor(min(area[1], t1 + PAD, a + MAX_CLIP) * 1000) / 1000
        if b - a < MIN_CLIP:
            continue
        merged = []
        for x, y in sorted(clips + [(a, b)]):
            if merged and x <= merged[-1][1]:
                merged[-1] = (merged[-1][0], min(max(merged[-1][1], y), merged[-1][0] + MAX_CLIP))
            else:
                merged.append((x, y))
        if len(merged) <= MAX_CLIPS:
            clips = merged
    return clips


def raw_window(located, sid, a, b):
    """(normalised, original) RAW text the anchors of one span put between a and b seconds."""
    layout, inverse = located["layout"][sid], [(t, x) for x, t in own_anchors(located, sid)]
    low = max(0, int(between(inverse, a)) - layout["offset"])
    high = min(len(layout["text"]), math.ceil(between(inverse, b)) - layout["offset"])
    expected = layout["text"][low:high]
    return expected, layout["raw"][layout["places"][low]:layout["places"][high - 1] + 1] if expected else ""


def hear(a, b, sid, located, ranges, pcm, transcribe):
    """TinyASR on one clip, beside the RAW text the anchors put at the same time."""
    index = next((i for i, (x, y) in enumerate(ranges) if x <= a < b <= y), None)
    if index is None:
        raise Block("clip lies outside the allowed audio ranges")
    start = ranges[index][0]
    began = time.monotonic()
    words = transcribe(pcm[index][int((a - start) * SR) * 4:int((b - start) * SR) * 4], open_vad=True)
    seconds = time.monotonic() - began
    expected, raw = raw_window(located, sid, a, b)
    asr = " ".join(w["text"] for w in words)
    got = norm(asr)[0]
    status = "KHONG_RA_CHU" if not got else "KHOP" if distance(expected, got) <= MATCH else "LECH"
    return {"a": a, "b": b, "span": sid, "status": status, "raw": raw, "asr": asr, "asr_sec": seconds}


def judge(error, located, ranges, pcm, transcribe):
    """error: routed row. pcm: one float32 byte string per range. Never closes an error."""
    span = located["spans"].get(error["span"], "NOT_LOCATED")
    result = {"status": "CHUA_DINH_VI", "clips": [], "start": None, "end": None}
    if span == "NOT_LOCATED":
        return result
    for a, b in plan_clips(error["evidence"], span, located["layout"][error["span"]], own_anchors(located, error["span"]), ranges):
        result["clips"].append(hear(a, b, error["span"], located, ranges, pcm, transcribe))
    if not result["clips"]:
        result.update(start=span["start"], end=span["end"])
        return result
    seen = [c["status"] for c in result["clips"]]
    result["status"] = "LECH" if "LECH" in seen else "KHONG_RA_CHU" if "KHONG_RA_CHU" in seen else "KHOP"
    worst = next(c for c in result["clips"] if c["status"] == result["status"])
    result.update(start=worst["a"], end=worst["b"], worst=worst)
    return result


def blank_unit(method="CHUA_DINH_VI"):
    return {"startSec": None, "endSec": None, "method": method, "anchors": 0}


def timed_unit(located, ranges, sid, p0, p1):
    """Time of characters [p0, p1) of one located span, from code and anchors only."""
    layout, anchors, n = located["layout"][sid], own_anchors(located, sid), located["n"]
    off = layout["offset"]
    own = [(x - off, t) for x, t in anchors]

    def inside(value, anchor_time):  # keep the time inside the range that holds the nearest own anchor
        a, b = min(ranges, key=lambda r: max(r[0] - anchor_time, anchor_time - r[1], 0))
        return min(max(round(value, 3), a), b)

    start = inside(between(anchors, off + p0), own[0][1])
    end = inside(between(anchors, off + p1), own[-1][1])
    near = any(abs(x - p0) <= NEAR for x, _ in own) and any(abs(x + n - p1) <= NEAR for x, _ in own)
    return {"startSec": start, "endSec": end, "method": "NEO_CHU" if near else "NOI_SUY",
            "anchors": sum(p0 <= x < p1 for x, _ in own)}


def sentences(layout):
    """(start, end, text) of each RAW sentence, in normalised character positions."""
    at = 0
    for piece in layout["raw"].split("\u104b"):
        p0 = bisect.bisect_left(layout["places"], at)
        p1 = bisect.bisect_left(layout["places"], at + len(piece) + 1)
        at += len(piece) + 1
        if p1 > p0:
            yield p0, p1, piece.strip()


def timeline(located, ranges):
    """Start and end of every span and its sentences on the original audio. Never guesses."""
    out, last = {}, None
    for sid in sorted(located["spans"]):
        if located["spans"][sid] == "NOT_LOCATED":
            out[sid] = dict(blank_unit(), sentences=[])
            continue
        layout = located["layout"][sid]
        unit = timed_unit(located, ranges, sid, 0, len(layout["text"]))
        start, end = unit["startSec"], unit["endSec"]
        if end < start or last and (start < last[0] or end < last[1]):
            out[sid] = dict(blank_unit(), sentences=[])
            continue
        last = (start, end)
        unit["sentences"] = [dict(timed_unit(located, ranges, sid, p0, p1), index=i, text=text)
                             for i, (p0, p1, text) in enumerate(sentences(layout), 1)]
        out[sid] = unit
    return out


def smoke(directory):
    import numpy as np
    transcribe = build_engine(directory)
    tone = (0.2 * np.sin(2 * np.pi * 440 * np.arange(3 * SR) / SR)).astype(np.float32)
    if not isinstance(transcribe(tone.tobytes()), list):
        raise Block("TinyASR smoke call did not return a list")
    print("TinyASR smoke: build and call OK on generated tone.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--build", type=Path)
    group.add_argument("--smoke", type=Path)
    a = p.parse_args()
    try:
        build_engine(a.build) if a.build else smoke(a.smoke)
        return 0
    except (Block, OSError, subprocess.CalledProcessError) as exc:
        print("BLOCK:", exc if isinstance(exc, Block) else type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
