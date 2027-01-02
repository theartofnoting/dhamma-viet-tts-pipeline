"""Collect existing private TinyASR/Scribe receipts; never cut audio or call a model."""
import argparse
import csv
import hashlib
import io
import json
import math
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

VERSION = 1
REPO = Path(__file__).resolve().parents[2]
SHA = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
TINY_REV = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
TINY_STATUS = {"MACHINE_EVIDENCE_ONLY_NOT_AUDIO_PASS", "MACHINE_CANDIDATE_ONLY_NO_AUDIO_PASS",
               "MACHINE_LOCATOR_OWNER_REVIEW"}
SCRIBE_STATUS = "MACHINE_EVIDENCE_ONLY_NO_AUDIO_PASS"
APPROVAL = "PRIVATE_MACHINE_REVIEW_ONLY"
SCOPE = "OWNER_APPROVED_ORDINARY_LECTURE"
EXACT = "SCOPED_EXACT_CLIP_MACHINE_AGREEMENT"
CONTEXT = "SCOPED_CONTEXTUAL_MACHINE_AGREEMENT_NOT_EXACT_CLIP"
HOLD = "HOLD"
OWNER = "OWNER_RESOLUTION_KEEP"


class ReviewError(ValueError):
    pass


def fail(reason):
    raise ReviewError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def pin(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        fail("MISSING_OR_INVALID_SHA")
    return value


def external_path(path):
    p = Path(path).expanduser().resolve()
    if p == REPO or REPO in p.parents:
        fail("PRIVATE_PATH_INSIDE_REPOSITORY")
    return p


def read_json(path, expected=None):
    data = path.read_bytes()
    if expected is not None and sha(data) != pin(expected):
        fail("RECEIPT_SHA_MISMATCH")
    try:
        obj = json.loads(data)
    except (UnicodeError, ValueError):
        fail("INVALID_JSON")
    if not isinstance(obj, dict):
        fail("INVALID_JSON_OBJECT")
    return obj, sha(data)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def interval(value):
    if (not isinstance(value, list) or len(value) != 2 or
            not all(number(x) for x in value) or not 0 <= value[0] < value[1]):
        fail("INVALID_INTERVAL")
    return tuple(value)


def normalize(text):
    """NFC + decimal digits + whitespace only; preserve polarity letters and separators.

    Adjacent decimal digits separated by whitespace remain separate; punctuation
    is not discarded or interpreted as thousands/range/decimal notation.
    """
    if not isinstance(text, str):
        fail("INVALID_TEXT")
    s = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c
                for c in unicodedata.normalize("NFC", text))
    s = re.sub(r"\s+", " ", s).strip()
    # Whitespace between Myanmar/Latin word tokens is not semantic here;
    # preserve a delimiter specifically between two decimal digit sequences.
    return re.sub(r"(?<!\d) | (?!\d)", "", s)


def checked_words(items, window, scribe=False):
    if not isinstance(items, list) or not items:
        fail("EMPTY_WORDS")
    result = []
    previous = window[0]
    for item in items:
        if not isinstance(item, dict):
            fail("INVALID_WORD")
        text = item.get("text")
        if not isinstance(text, str) or not text:
            fail("INVALID_WORD")
        if scribe:
            pair, local = item.get("original_sec"), item.get("clip_relative_sec")
            if (not isinstance(local, list) or len(local) != 2 or
                    not all(number(x) for x in local) or
                    not 0 <= local[0] <= local[1] <= window[1] - window[0]):
                fail("INVALID_LOCAL_CLOCK")
            if not isinstance(pair, list) or len(pair) != 2 or not all(number(x) for x in pair):
                fail("INVALID_WORD_CLOCK")
            if any(abs((window[0] + x) - y) > 0.02 for x, y in zip(local, pair)):
                fail("DOUBLE_SHIFT_OR_CLOCK_MISMATCH")
            a, b = pair
        else:
            a, b = item.get("start"), item.get("end")
        if (not number(a) or not number(b) or not window[0] <= a <= b <= window[1]
                or a < previous):
            fail("INVALID_OR_NONMONOTONIC_WORD_CLOCK")
        previous = a
        result.append((text, a, b))
    return result


def _safe_receipt(receipt, allowed_status):
    if receipt.get("status", receipt.get("gate")) not in allowed_status:
        fail("RECEIPT_NOT_MACHINE_EVIDENCE")
    if any(receipt.get(k) is True for k in ("role_hold", "privacy_hold", "rights_hold", "chant_hold",
                                           "acoustic_pass", "publication_pass", "tts_pass")):
        fail("RECEIPT_HOLD_OR_UNSUPPORTED_PASS")
    if receipt.get("holds"):
        fail("RECEIPT_HOLD")


def scribe_words(doc, job, clip):
    _safe_receipt(doc, {SCRIBE_STATUS})
    r = doc.get("receipt")
    if not isinstance(r, dict):
        fail("MISSING_SCRIBE_RECEIPT")
    _safe_receipt(r, {SCRIBE_STATUS})
    if r.get("model_id") != "scribe_v3" or doc.get("request_status") != 200:
        fail("WRONG_MODEL_OR_REQUEST_STATUS")
    if doc.get("provider_language") != "mya" or r.get("language") != "mya":
        fail("WRONG_LANGUAGE")
    if r.get("source_sha256") != job["source_sha256"]:
        fail("SOURCE_SHA_MISMATCH")
    if job.get("source_id") and r.get("source_id") != job["source_id"]:
        fail("SOURCE_ID_MISMATCH")
    if r.get("clip_sha256") != job["clip_sha256"]:
        fail("CLIP_SHA_MISMATCH")
    if interval([r.get("start_s"), r.get("end_s")]) != clip:
        fail("CLIP_INTERVAL_MISMATCH")
    if (not number(r.get("clip_duration_s")) or
            abs(r["clip_duration_s"] - (clip[1] - clip[0])) > 0.02):
        fail("CLIP_DURATION_MISMATCH")
    if doc.get("out_of_range_words_rejected", 0) != 0:
        fail("SCRIBE_WORDS_REJECTED")
    words = checked_words(doc.get("words"), clip, scribe=True)
    if normalize("".join(w[0] for w in words)) != normalize(doc.get("text")):
        fail("SCRIBE_TEXT_WORDS_MISMATCH")
    return words


def tiny_windows(doc, job, clip):
    _safe_receipt(doc, TINY_STATUS)
    # Native local receipts carry either model_revision or PR23 engine metadata.
    model = doc.get("model")
    if isinstance(model, dict):
        if model.get("engine") != "tinyasr" or model.get("revision") != TINY_REV:
            fail("WRONG_TINY_MODEL")
    elif doc.get("model_revision") != TINY_REV or model not in (None, "TinyASR", "tinyasr"):
        fail("WRONG_TINY_MODEL")
    if doc.get("audio_sha256", doc.get("source_sha256")) != job["source_sha256"]:
        fail("SOURCE_SHA_MISMATCH")
    source_id = doc.get("source_id", doc.get("audio_id"))
    if job.get("source_id") and source_id and source_id != job["source_id"]:
        fail("SOURCE_ID_MISMATCH")
    if "windows" in doc:
        if not isinstance(doc["windows"], list) or not doc["windows"]:
            fail("MISSING_TINY_WINDOWS")
        entries = doc["windows"]
    else:
        entries = [doc]
    out = []
    for w in entries:
        window = interval(w.get("window", w.get("clip_original_sec",
                          w.get("clip_original_s", w.get("search_window_sec")))))
        if not window[0] <= clip[0] < clip[1] <= window[1]:
            continue
        exact_sha = w.get("clip_sha256", doc.get("clip_sha256"))
        if exact_sha is not None:
            # A claimed exact SHA must actually correspond to this physical window.
            if window != clip or pin(exact_sha) != job["clip_sha256"]:
                fail("TINY_CLIP_SHA_OR_INTERVAL_MISMATCH")
            exact = True
        else:
            # Contextual evidence is not physical clip identity. Require pin of actual decoded PCM.
            pcm = w.get("pcm_sha256", doc.get("pcm_sha256"))
            if pcm is None:
                chunks = w.get("chunks", doc.get("chunks", []))
                if not isinstance(chunks, list) or len(chunks) != 1:
                    fail("MISSING_TINY_PCM_PIN")
                if interval(chunks[0].get("search_sec")) != window:
                    fail("TINY_PCM_WINDOW_MISMATCH")
                pcm = chunks[0].get("decoded_pcm_sha256")
            pin(pcm)
            exact = False
        words = checked_words(w.get("words"), window)
        # Entire word (including both clocks) must be contained in the approved interval.
        inside = [x for x in words if clip[0] <= x[1] <= x[2] <= clip[1]]
        if inside:
            out.append((inside, exact))
    if not out:
        fail("NO_TINY_WORDS_IN_APPROVED_INTERVAL")
    # Multiple containing windows need disambiguation; never choose a convenient one.
    if len(out) != 1:
        fail("AMBIGUOUS_TINY_WINDOWS")
    return out[0]


def match(words, target, scribe):
    # Native Tiny word tokens omit spacing; join them with a separator to avoid
    # accidentally fusing adjacent numeric tokens. Scribe supplies explicit spacing.
    render = "".join(x[0] for x in words) if scribe else " ".join(x[0] for x in words)
    normalized = normalize(render)
    left, right = normalize(target.get("left")), normalize(target.get("right"))
    if not left or not right:
        fail("MISSING_CONTEXT_ANCHOR")
    values = target.get("values")
    if not isinstance(values, list) or not values:
        fail("MISSING_TARGET_VALUES")
    forms = [normalize(x) for x in values]
    if any(not x for x in forms) or len(forms) != len(set(forms)):
        fail("INVALID_OR_DUPLICATE_TARGET_VARIANT")
    if target.get("kind") not in ("number", "polarity", "term"):
        fail("INVALID_TARGET_KIND")
    if target["kind"] == "polarity":
        cue = normalize(target.get("explicit_cue"))
        if not cue or any(cue not in form for form in forms):
            fail("POLARITY_REQUIRES_EXPLICIT_CUE")
    hits = []
    for form in forms:
        needle = left + form + right
        # Exact contiguous target and both anchors; no fuzzy matching.
        # For numeric anchors, matching a joined needle can only be conservative.
        starts = []
        at = normalized.find(needle)
        while at >= 0:
            starts.append(at)
            at = normalized.find(needle, at + 1)
        hits.extend([form] * len(starts))
    if len(hits) != 1:
        fail("TARGET_UNLOCATED_OR_AMBIGUOUS")
    # Zero-duration lexical pieces (including collapsed numeral tokens) cannot
    # establish a valid word clock for an automatic agreement. Ignore spacing/punctuation.
    if any(a == b and any(c.isalnum() or c.isalpha() or unicodedata.category(c).startswith("M")
                         for c in text) for text, a, b in words):
        fail("ZERO_DURATION_LEXICAL_TOKEN")
    return hits[0]


def result(job, manifest_dir):
    row = {"target_id": job["target_id"], "status": HOLD, "reason": "", "agreement": None,
           "audio_pass": False, "role_pass": False, "rights_pass": False,
           "tts_pass": False, "publication_pass": False, "training_eligible": False,
           "source_sha256": job.get("source_sha256"), "clip_sha256": job.get("clip_sha256"),
           "absolute_source_sec": job.get("absolute_source_sec"), "receipt_sha256": {},
           "machine_readings": {}, "owner_resolution_ref": None}
    try:
        pin(job.get("source_sha256"))
        pin(job.get("clip_sha256"))
        clip = interval(job.get("absolute_source_sec"))
        if job.get("scope_status") != SCOPE or job.get("holds") != []:
            fail("UNAPPROVED_SCOPE_OR_HOLD")
        if job.get("owner_resolution") is not None:
            if not isinstance(job["owner_resolution"], str) or not job["owner_resolution"].strip():
                fail("INVALID_OWNER_RESOLUTION")
            row.update(status=OWNER, reason="OWNER_DECISION_RECORDED_NOT_MACHINE_AGREEMENT",
                       owner_resolution_ref=job["owner_resolution"])
            return row
        refs = job.get("receipts")
        if not isinstance(refs, dict) or set(refs) != {"tiny", "scribe"}:
            fail("MISSING_PAIRED_RECEIPTS")
        docs = {}
        for name, ref in refs.items():
            if not isinstance(ref, dict) or not isinstance(ref.get("path"), str):
                fail("MISSING_PAIRED_RECEIPTS")
            path = external_path(manifest_dir / ref["path"])
            docs[name], row["receipt_sha256"][name] = read_json(path, pin(ref.get("sha256")))
        if row["receipt_sha256"]["tiny"] == row["receipt_sha256"]["scribe"]:
            fail("NON_INDEPENDENT_RECEIPTS")
        sw = scribe_words(docs["scribe"], job, clip)
        tw, exact = tiny_windows(docs["tiny"], job, clip)
        target = job.get("target")
        if not isinstance(target, dict):
            fail("MISSING_TARGET")
        readings = {}
        for label, words, is_scribe in (("scribe", sw, True), ("tiny", tw, False)):
            try:
                readings[label] = {"target": match(words, target, is_scribe), "reason": "EXACT_CONTEXT_MATCH"}
            except ReviewError as exc:
                readings[label] = {"target": None, "reason": str(exc)}
        row["machine_readings"] = readings
        s, t = readings["scribe"]["target"], readings["tiny"]["target"]
        if s is None or t is None:
            fail("ONE_OR_BOTH_TARGETS_UNRESOLVED")
        if s != t:
            fail("MACHINE_TARGET_DISAGREEMENT")
        row.update(status=EXACT if exact else CONTEXT,
                   reason="EXACT_TARGET_AND_CONTEXT_MATCH", agreement=s)
    except ReviewError as exc:
        row["reason"] = str(exc)
    except (OSError, TypeError, KeyError, ValueError, OverflowError):
        row["reason"] = "MISSING_OR_INVALID_RECEIPT_OR_TARGET"
    return row


def checkpoint(path, payload):
    # Same content is reusable; mismatched or partial content is never overwritten.
    if path.exists():
        if path.is_symlink() or path.read_bytes() != payload:
            fail("CHECKPOINT_MISMATCH_NO_OVERWRITE")
        return
    with path.open("xb") as stream:
        stream.write(payload)
    if path.read_bytes() != payload:
        fail("CHECKPOINT_READBACK_MISMATCH")


def run(manifest_path, output_dir):
    mp = external_path(manifest_path)
    out = external_path(output_dir)
    manifest, manifest_sha = read_json(mp)
    if manifest.get("approval") != APPROVAL:
        fail("PRIVATE_APPROVAL_REQUIRED")
    jobs = manifest.get("targets")
    if not isinstance(jobs, list) or not jobs:
        fail("EMPTY_TARGETS")
    ids, scopes = set(), set()
    for j in jobs:
        if not isinstance(j, dict):
            fail("INVALID_TARGET")
        name = j.get("target_id")
        if not isinstance(name, str) or not ID.fullmatch(name) or name in ids:
            fail("DUPLICATE_OR_INVALID_TARGET_ID")
        ids.add(name)
        scope = sha(json_bytes([j.get("source_sha256"), j.get("absolute_source_sec"),
                                j.get("clip_sha256"), j.get("target")]))
        if scope in scopes:
            fail("DUPLICATE_TARGET_SCOPE")
        scopes.add(scope)
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    rows = []
    for job in jobs:
        row = result(job, mp.parent)
        # Include observed output in immutable checkpoint key so later-arriving
        # receipts create a new outcome instead of overwriting pending evidence.
        row["schema_version"] = VERSION
        row["job_sha256"] = sha(json_bytes(job))
        payload = json_bytes(row)
        filename = f'{job["target_id"]}-{sha(payload)}.json'
        checkpoint(out / filename, payload)
        rows.append(row)
    report = {"schema_version": VERSION, "manifest_sha256": manifest_sha,
              "counts": dict(Counter(x["status"] for x in rows)), "targets": rows}
    payload = json_bytes(report)
    prefix = "summary-" + sha(payload)
    checkpoint(out / (prefix + ".json"), payload)
    buf = io.StringIO(newline="")
    fields = ["target_id", "status", "reason", "agreement", "source_sha256", "clip_sha256",
              "absolute_source_sec", "receipt_sha256", "machine_readings", "owner_resolution_ref",
              "audio_pass", "role_pass", "rights_pass",
              "tts_pass", "publication_pass", "training_eligible", "job_sha256"]
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        item = dict(row)
        for field in ("absolute_source_sec", "receipt_sha256", "machine_readings"):
            item[field] = json.dumps(item[field], ensure_ascii=False, sort_keys=True)
        # Private CSV still protects spreadsheet formula interpolation.
        for key, value in item.items():
            if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
                item[key] = "'" + value
        writer.writerow(item)
    checkpoint(out / (prefix + ".csv"), buf.getvalue().encode("utf-8"))
    return report["counts"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", help="Private JSON manifest, outside checkout")
    parser.add_argument("output", help="Private output directory, outside checkout")
    args = parser.parse_args()
    try:
        counts = run(args.manifest, args.output)
    except (ReviewError, OSError, ValueError, TypeError, OverflowError) as exc:
        # Never print receipt bodies, paths or target text.
        print(str(exc) if isinstance(exc, ReviewError) else "INVALID_INPUT_OR_OUTPUT", file=sys.stderr)
        return 2
    print(json.dumps(counts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
