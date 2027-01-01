#!/usr/bin/env python3
"""Paid, last and optional: blind transcription of one clip per request. Gemini never sees RAW,
drafts or the TinyASR text. Every call is capped, budgeted and receipted before it is sent.
"""
import base64
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import tempfile
import time
import urllib.request

from aon_batch_text_review import Block, NoRedirect, read_json, sha, stable, write_json
from aon_flash_review import BASE, clip_audio
from tinyasr_check import MATCH, distance, norm

PRICES = {"gemini-3.1-flash-lite": (0.25, 0.75), "gemini-3.8-flash": (0.75, 3.75)}  # USD per 1M, Flex (in, out)
MODEL = "gemini-3.1-flash-lite"
MAX_OUTPUT = 2048
INSTRUCTION = ("The audio is Burmese. Write down exactly the Burmese you hear; mark unclear parts [?]; do not translate "
               "or correct; count repeated Sadhu only if clearly heard. Set unclear to true if any part is unclear. "
               "Return JSON only and echo error_id and clip_sha256 unchanged.")
SCHEMA = {"type": "object", "additionalProperties": False,
          "properties": {"error_id": {"type": "string"}, "clip_sha256": {"type": "string"},
                         "heard": {"type": "string"}, "unclear": {"type": "boolean"}},
          "required": ["error_id", "clip_sha256", "heard", "unclear"]}


def http(model, body, key):
    """One Flex request, no retry. Without a key no key header is sent (a proxy may add it)."""
    headers = {"Content-Type": "application/json"}
    if key:
        headers["x-goog-api-key"] = key
    req = urllib.request.Request(BASE + model + ":generateContent", data=stable(body).encode("utf-8"), method="POST", headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=1200) as res:
        return json.loads(res.read()), res.headers.get("X-Gemini-Service-Tier", "")


def prompt(error_id, clip_sha):
    return INSTRUCTION + "\n" + stable({"error_id": error_id, "clip_sha256": clip_sha})


def request_body(error_id, clip, max_output=MAX_OUTPUT):
    parts = [{"inlineData": {"mimeType": "audio/mpeg", "data": base64.b64encode(clip).decode()}},
             {"text": prompt(error_id, sha(clip))}]
    return {"contents": [{"role": "user", "parts": parts}], "serviceTier": "flex",
            "generationConfig": {"maxOutputTokens": max_output, "thinkingConfig": {"thinkingLevel": "LOW"},
                                 "responseMimeType": "application/json", "responseJsonSchema": SCHEMA}}


def price(model):
    if model not in PRICES:
        raise Block("unknown model: no price, no call")
    return PRICES[model]


def worst_usd(model, seconds, max_output=MAX_OUTPUT):
    rate_in, rate_out = price(model)
    text = len(prompt("E" + "0" * 16, "0" * 64).encode("utf-8"))
    tokens = math.ceil((32 * seconds + text / 2) * 1.15) + 500
    return (tokens * rate_in + max_output * rate_out) / 1_000_000


def parse_answer(response, error_id, clip_sha):
    candidates = response["candidates"]
    if len(candidates) != 1 or candidates[0].get("finishReason") != "STOP":
        raise ValueError("incomplete answer")
    x = json.loads("".join(p.get("text", "") for p in candidates[0]["content"]["parts"] if not p.get("thought")))
    if (not isinstance(x, dict) or set(x) != set(SCHEMA["required"]) or x["error_id"] != error_id
            or x["clip_sha256"] != clip_sha or not isinstance(x["heard"], str) or type(x["unclear"]) is not bool):
        raise ValueError("schema or echo mismatch")
    return x


def compare(heard, raw, asr):
    h, r, a = norm(heard)[0], norm(raw)[0], norm(asr)[0]
    if h and distance(h, r) <= MATCH:
        return "NGUON_CO_VE_DUNG"
    if h and distance(h, a) <= MATCH:
        return "NGUON_CO_VE_SAI"
    return "BA_BAN_KHAC_NHAU"


def too_many_invalid(receipts):
    """2 invalid of the first 3 answers, or later more than 20% invalid."""
    answered = [r for r in receipts if r["state"] in ("COMPLETE", "HOLD")]
    bad = sum(r["state"] == "HOLD" for r in answered)
    return bad >= 2 if len(answered) <= 3 else bad > 0.2 * len(answered)


def result(receipt, clip, status=None):
    heard = receipt.get("heard", "") if receipt else ""
    return {"status": status or compare(heard, clip["raw"], clip["asr"]), "heard": heard,
            "valid": bool(receipt) and receipt["state"] == "COMPLETE",
            "usd": receipt["spent_usd"] if receipt else 0.0, "called_utc": receipt["called_utc"] if receipt else ""}


def listen(candidates, audio, audio_sha, ranges, receipts, budget, max_calls, key, call=http, model=MODEL, max_output=MAX_OUTPUT):
    """candidates: [(id, clip)], clip has a, b, raw, asr. Returns ({id: result}, plan).

    Money and call caps count every receipt of this talk, from earlier runs too.
    """
    price(model)
    receipts = Path(receipts)
    old = sorted((read_json(p) for p in receipts.glob("*.json")), key=lambda r: r["called_utc"])
    plan = {"calls": 0, "worst_usd": 0.0, "sent": 0, "stopped_invalid": False}
    todo, planned, results = [], set(), {}

    def earlier(ident, source):
        return next((r for r in old if r["source_key"] == source), None) or next(
            (r for r in old if r["error_id"] == ident and r["model"] == model), None)

    for ident, clip in candidates:
        a, b = clip["a"], clip["b"]
        if not any(x <= a < b <= y for x, y in ranges):
            raise Block("clip lies outside the allowed audio ranges")
        source = sha(stable([audio_sha, a, b, model, INSTRUCTION]).encode("utf-8"))
        todo.append((ident, clip, source))
        if source not in planned and not earlier(ident, source):
            planned.add(source)
            plan["calls"] += 1
            plan["worst_usd"] += worst_usd(model, b - a, max_output)
    stopped = False
    for ident, clip, source in todo:
        before = earlier(ident, source)
        if before:
            if before["state"] == "COMPLETE" and before["source_key"] == source:
                results[ident] = result(before, clip)
                if before["error_id"] != ident:
                    results[ident]["usd"] = 0.0
            else:
                results[ident] = result(before if before["source_key"] == source else None, clip, "HOLD_KHONG_GUI_LAI")
            continue
        cost = worst_usd(model, clip["b"] - clip["a"], max_output)
        plan["stopped_invalid"] = too_many_invalid(old)
        if (budget <= 0 or stopped or plan["stopped_invalid"] or len(old) >= max_calls
                or sum(r["reserved_usd"] for r in old) + cost > budget):
            results[ident] = result(None, clip, "CHUA_GOI_GEMINI")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clip.mp3"
            clip_audio(audio, path, clip["a"], clip["b"])
            data = path.read_bytes()
        body = request_body(ident, data, max_output)
        receipt = {"state": "STARTED", "error_id": ident, "clip_sha256": sha(data), "source_key": source, "model": model,
                   "clip_start_sec": clip["a"], "clip_end_sec": clip["b"],
                   "called_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                   "reserved_usd": cost, "spent_usd": cost, "usage_known": False}
        target = receipts / (source + ".json")
        write_json(target, receipt)
        old.append(receipt)
        plan["sent"] += 1
        began = time.monotonic()
        try:
            response, tier = call(model, body, key)
            usage = response.get("usageMetadata") or {}
            if (tier or usage.get("serviceTier", "")).lower() != "flex":
                raise Block("Flex tier not confirmed")
        except Exception:
            stopped = True  # the call may have been billed: keep the receipt, send nothing more
            results[ident] = result(receipt, clip, "HOLD")
            continue
        receipt["seconds"] = time.monotonic() - began
        if type(usage.get("promptTokenCount")) is int:
            rate_in, rate_out = price(model)
            out = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
            receipt.update(spent_usd=(usage["promptTokenCount"] * rate_in + out * rate_out) / 1_000_000, usage_known=True)
        try:
            x = parse_answer(response, ident, sha(data))
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            receipt["state"] = "HOLD"  # kept as it is: never repaired, never sent again
            results[ident] = result(receipt, clip, "HOLD")
        else:
            receipt.update(state="COMPLETE", heard=x["heard"], unclear=x["unclear"])
            results[ident] = result(receipt, clip)
        write_json(target, receipt)
    plan["stopped_invalid"] = too_many_invalid(old)
    return results, plan
