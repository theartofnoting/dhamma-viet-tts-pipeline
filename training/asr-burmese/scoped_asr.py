"""Private, machine-only ASR workflow; no hosted inference or publication.

All audio, source, ranges and output directories come from a private manifest.
A physical clip is the only input to either recognizer. Its local word clock
is shifted once to the original recording clock.
"""
from __future__ import annotations

import gc
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Callable

SR = 16000
CHUNK_SECONDS = 600
TINY_REV = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"  # public engine commit
NEAR = 20
MIN_GRAMS = 3
ANCHOR_CHARS = 120
HEX = re.compile(r"[0-9a-f]{64}")
SAFE_NAME = re.compile(r"[A-Za-z0-9_-]{1,60}")


class ScopeError(RuntimeError):
    pass


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    with Path(path).open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1048576), b""):
            digest.update(block)
    return digest.hexdigest()


def read_pinned(path, expected, *, text=False):
    path = Path(path).expanduser().resolve(strict=True)
    if not isinstance(expected, str) or not HEX.fullmatch(expected):
        raise ScopeError("Missing or malformed SHA-256 pin")
    if sha_file(path) != expected:
        raise ScopeError("Pinned input bytes do not match SHA-256")
    if text:
        data = path.read_bytes()
        if sha_bytes(data) != expected:
            raise ScopeError("Source bytes changed during read")
        return data.decode("utf-8")
    return path


def utf16_slice(text, start, end):
    if type(start) is not int or type(end) is not int or start < 0 or end <= start:
        raise ScopeError("Invalid UTF-16 range")
    encoded = text.encode("utf-16-le")
    if 2 * end > len(encoded):
        raise ScopeError("Range exceeds source")
    try:
        return encoded[2 * start:2 * end].decode("utf-16-le")
    except UnicodeDecodeError:
        raise ScopeError("Range cuts a surrogate pair") from None


def duration(audio):
    value = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
        check=True, capture_output=True, text=True
    ).stdout.strip()
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ScopeError("No valid measured duration")
    return seconds


def valid_window(window, total):
    if not isinstance(window, list) or len(window) != 2:
        raise ScopeError("Explicit search_window_sec required")
    if any(type(x) not in (float, int) for x in window):
        raise ScopeError("Invalid window number")
    a, b = map(float, window)
    if not all(map(math.isfinite, (a, b))) or not 0 <= a < b <= total:
        raise ScopeError("Window outside measured duration")
    return a, b


def decode_clip(audio, start, end):
    # Do not transcribe uncut full input with clip_timestamps: that clock is absolute.
    pcm = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start),
         "-i", str(audio), "-t", str(end - start), "-ac", "1",
         "-ar", str(SR), "-f", "f32le", "-"],
        check=True, capture_output=True
    ).stdout
    if len(pcm) % 4:
        raise ScopeError("Decoded PCM length not divisible by float32 size")
    return pcm


def local_to_absolute(words, clip_start, clip_duration):
    """Accept only clip-local timestamps; reject already-absolute/out-of-range times."""
    if not math.isfinite(clip_start) or not math.isfinite(clip_duration) or clip_duration < 0:
        raise ScopeError("Invalid clip clock")
    out = []
    for word in words:
        text = word["text"]
        a, b = word["start"], word["end"]
        if (not isinstance(text, str) or type(a) not in (int, float)
                or type(b) not in (int, float) or not all(map(math.isfinite, (a, b)))
                or not 0 <= a < b <= clip_duration):
            raise ScopeError("ASR returned a non-local or invalid word clock")
        if out and a + clip_start < out[-1]["start"]:
            raise ScopeError("ASR words not monotonic")
        out.append({"text": text, "start": a + clip_start, "end": b + clip_start})
    return out


def recognize_window(audio, window, transcribe, decode=decode_clip):
    a, b = window
    words, chunks = [], []
    at = a
    while at < b:
        stop = min(at + CHUNK_SECONDS, b)
        pcm = decode(audio, at, stop)
        seconds = min(len(pcm) / (4 * SR), stop - at)
        # Empty PCM or no words is not evidence that no speech occurred.
        local = transcribe(pcm) if seconds else []
        # Model timestamp granularity can round the tail fraction beyond PCM.
        # Discard those words, rather than clipping or moving timestamps.
        clipped = []
        for w in local:
            a0, b0 = w.get("start"), w.get("end")
            if (type(a0) in (int, float) and type(b0) in (int, float)
                    and 0 <= a0 < seconds < b0 <= seconds + 0.02):
                continue  # discard only a near-boundary rounding artifact
            clipped.append(w)
        absolute = local_to_absolute(clipped, at, seconds)
        words.extend(absolute)
        chunks.append({"search_sec": [at, stop], "decoded_pcm_sha256": sha_bytes(pcm),
                       "decoded_seconds": seconds})
        del pcm, local, clipped, absolute
        at = stop
    return words, chunks


def make_anchors(raw):
    # For short spans, do not feed overlapping edge anchors to the chain matcher.
    if len(raw) <= 2 * ANCHOR_CHARS:
        return {"whole": raw}
    return {"begin": raw[:ANCHOR_CHARS], "end": raw[-ANCHOR_CHARS:]}


def aligned_words(raw, words, locator, own_anchors, search_window):
    """Use only measured matched-edge bounds, never interpolation or extrapolation."""
    anchors = make_anchors(raw)
    empty = {"status": "UNLOCATED_OR_UNSAFE", "machine_locator_sec": None,
             "words": [], "acoustic_pass": False}
    if not words:
        return empty
    loc = locator(anchors, words)
    if set(loc["layout"]) != set(anchors) or set(loc["spans"]) != set(anchors):
        return empty
    n = loc["n"]
    for key, layout in loc["layout"].items():
        matched = own_anchors(loc, key)
        if (loc["spans"].get(key) == "NOT_LOCATED" or len(matched) < MIN_GRAMS):
            return empty
        left = matched[0][0] - layout["offset"]
        right = matched[-1][0] - layout["offset"] + n
        if left > NEAR or len(layout["text"]) - right > NEAR:
            return empty
    first = loc["spans"][next(iter(anchors))]["start"]
    last = loc["spans"][next(reversed(anchors))]["end"]
    if not search_window[0] <= first < last <= search_window[1]:
        return empty
    selected = [w for w in words if first <= w["start"] < w["end"] <= last]
    if not selected:
        return empty
    return {"status": "MACHINE_LOCATOR_OWNER_REVIEW", "machine_locator_sec": [first, last],
            "words": selected, "acoustic_pass": False}


def verify_existing(out, name, expected):
    """Skip only an exact complete result with scope/input/model and byte hashes matching."""
    if not SAFE_NAME.fullmatch(name):
        raise ScopeError("Unsafe output name")
    paths = [Path(out) / (name + suffix) for suffix in (".txt", ".json", ".receipt.json")]
    if not any(p.exists() for p in paths):
        return None
    if not all(p.is_file() for p in paths):
        raise ScopeError("Partial checkpoint; do not overwrite")
    receipt = json.loads(paths[2].read_text(encoding="utf-8"))
    doc = json.loads(paths[1].read_text(encoding="utf-8"))
    words = doc.get("words")
    if not isinstance(words, list):
        raise ScopeError("Checkpoint does not have a word list")
    expected_text = (" ".join(w["text"] for w in words) + "\n") if words else ""
    if (receipt.get("txt_sha256") != sha_file(paths[0])
            or receipt.get("json_sha256") != sha_file(paths[1])
            or paths[0].read_bytes() != expected_text.encode("utf-8")
            or receipt.get("status") != doc.get("status")
            or receipt.get("acoustic_pass") is not False
            or any(doc.get(k) != v for k, v in expected.items())):
        raise ScopeError("Checkpoint scope or hash mismatch; do not overwrite")
    if "source_range_utf16" in expected:
        interval = doc.get("machine_locator_sec")
        if doc.get("status") == "UNLOCATED_OR_UNSAFE":
            if interval is not None or words:
                raise ScopeError("Unsafe checkpoint cannot retain words")
        elif (doc.get("status") != "MACHINE_LOCATOR_OWNER_REVIEW"
              or not isinstance(interval, list) or len(interval) != 2
              or not expected["search_window_sec"][0] <= interval[0] < interval[1] <= expected["search_window_sec"][1]
              or not words or not all(interval[0] <= w["start"] < w["end"] <= interval[1] for w in words)):
            raise ScopeError("Scoped checkpoint words outside its measured locator")
    return receipt


def output_pair(out, name, payload):
    """Commit TXT+JSON without overwrite. A separate receipt is the completion marker."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not SAFE_NAME.fullmatch(name):
        raise ScopeError("Unsafe output name")
    paths = [out / (name + suffix) for suffix in (".txt", ".json", ".receipt.json")]
    if any(p.exists() for p in paths):
        # Existing partial/or complete artifacts are not overwritten.
        raise ScopeError("Output exists; verify receipt or use a new approved run directory")
    words = payload.pop("words")
    txt = (" ".join(w["text"] for w in words) + "\n") if words else ""
    doc = dict(payload, words=words)
    data = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
    texts = [txt.encode("utf-8"), data]
    # Raw transcript may exist only in an explicitly private output directory.
    for path, value in zip(paths[:2], texts):
        with path.open("xb") as stream:
            stream.write(value)
    receipt = {"status": payload["status"], "acoustic_pass": False,
               "txt_sha256": sha_file(paths[0]), "json_sha256": sha_file(paths[1])}
    for path, value in zip(paths[:2], texts):
        if sha_file(path) != sha_bytes(value):
            raise ScopeError("Output hash mismatch")
    with paths[2].open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, sort_keys=True)
    return receipt


def run_manifest(manifest_path, output_root, transcribe: Callable,
                 locator: Callable, own_anchors: Callable, model_receipt: dict, repo_root):
    """Read user-side manifest. No transcript leaves process except explicitly scoped files."""
    path = Path(manifest_path).expanduser().resolve(strict=True)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("approval") != "PRIVATE_MACHINE_REVIEW_ONLY":
        raise ScopeError("Explicit private scope approval required")
    out = Path(output_root).expanduser().resolve()
    repo = Path(repo_root).resolve()
    if out == repo or repo in out.parents or path == repo or repo in path.parents:
        raise ScopeError("Private manifest/output must be outside repository")
    if not manifest.get("talks"):
        raise ScopeError("Empty manifest")
    names = set()
    results = []
    for job in manifest["talks"]:
        name = job["job_id"]
        if not isinstance(name, str) or not SAFE_NAME.fullmatch(name) or name in names:
            raise ScopeError("Duplicate or unsafe job identifier")
        names.add(name)
        audio = read_pinned(job["audio_path"], job["audio_sha256"])
        total = duration(audio)
        base = {"audio_sha256": job["audio_sha256"], "duration_sec": total,
                "model": model_receipt, "acoustic_pass": False, "role_pass": False,
                "tts_pass": False, "publication_pass": False}
        if job["mode"] == "full":
            if job.get("allow_full_transcript") is not True or job.get("ranges"):
                raise ScopeError("Full mode requires explicit full-transcript authorization")
            existing = verify_existing(out, name, base)
            if existing:
                results.append(existing)
                continue
            words, chunks = recognize_window(audio, (0.0, total), transcribe)
            if sha_file(audio) != job["audio_sha256"]:
                raise ScopeError("Audio changed during ASR")
            status = "MACHINE_ONLY_NOT_AUDIO_PASS" if words else "NO_MACHINE_WORDS_NOT_NO_SPEECH"
            results.append(output_pair(out, name, dict(base, words=words, chunks=chunks, status=status)))
            del words
        elif job["mode"] == "scoped":
            raw = read_pinned(job["raw_path"], job["raw_sha256"], text=True)
            ranges = job.get("ranges", [])
            if not ranges:
                raise ScopeError("No approved scoped ranges")
            previous = -1
            groups = {}
            for index, scope in enumerate(ranges):
                a, b = scope["source_range_utf16"]
                fragment = utf16_slice(raw, a, b)
                if a < previous or sha_bytes(fragment.encode("utf-8")) != scope["source_sha256"]:
                    raise ScopeError("Overlapping/nonmonotonic or unpinned source span")
                previous = b
                window = valid_window(scope["search_window_sec"], total)
                expected = dict(base, raw_sha256=job["raw_sha256"],
                                source_range_utf16=scope["source_range_utf16"],
                                source_sha256=scope["source_sha256"],
                                search_window_sec=list(window))
                existing = verify_existing(out, f"{name}-{index:03d}", expected)
                if existing:
                    results.append(existing)
                else:
                    groups.setdefault(window, []).append((index, scope, fragment))
            # Full raw and entire search-window text are transient only.
            del raw
            for window, spans in groups.items():
                words, chunks = recognize_window(audio, window, transcribe)
                if sha_file(audio) != job["audio_sha256"]:
                    raise ScopeError("Audio changed during ASR")
                for index, scope, fragment in spans:
                    located = aligned_words(fragment, words, locator, own_anchors, window)
                    record = dict(base, **located, raw_sha256=job["raw_sha256"],
                                  source_range_utf16=scope["source_range_utf16"],
                                  source_sha256=scope["source_sha256"],
                                  search_window_sec=list(window), chunks=chunks)
                    results.append(output_pair(out, f"{name}-{index:03d}", record))
                del words
                gc.collect()
        else:
            raise ScopeError("Unknown review mode")
    return results
