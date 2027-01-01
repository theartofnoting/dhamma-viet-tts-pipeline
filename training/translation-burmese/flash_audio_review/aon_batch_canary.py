"""One authorized synthetic Batch API QA canary; never accepts private data.
Only the initial trusted deployment may submit; subsequent runs reconcile/poll.
No fallback, no retry of submission, no raw provider response or key in output.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

MODEL = "gemini-3.8-flash"
BASE = "https://generativelanguage.googleapis.com/v1beta/"
DISPLAY = "aon-batch-qa-canary-20270101-once"
REQUEST_KEY = "synthetic-envi-qa-001"
MAX_OUTPUT = 512
MAX_USD = 0.01
INPUT_RATE = 0.75 / 1_000_000
OUTPUT_RATE = 3.75 / 1_000_000
PROMPT = """Independent EN to VI reviewer, synthetic test only.
Compare the two passages, identify numeric or polarity contradictions.
P001 EN: There are five bowls. VI: Có sáu cái bát.
P002 EN: He did not speak. VI: Ông ấy đã nói.
Return JSON findings with one entry per mismatching Pxxx, id and issue type
(NUMBER or POLARITY). No translation, no other content."""
EXPECTED = {"P001": "NUMBER", "P002": "POLARITY"}
TERMINAL = {"JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED"}
PENDING = {"JOB_STATE_PENDING", "JOB_STATE_RUNNING", "JOB_STATE_QUEUED", "JOB_STATE_UPDATING", "JOB_STATE_PAUSED"}

class Block(RuntimeError):
    pass

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def request(path, key, body=None):
    # Only the constant Google API origin is used, redirects disabled.
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, headers={"x-goog-api-key": key,
        "Accept": "application/json", "Content-Type": "application/json"},
        method="GET" if body is None else "POST")
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=45) as res:
            value = json.load(res)
    except urllib.error.HTTPError as exc:
        # Never echo body, header, credential, or source identifiers.
        raise Block(f"HTTP {exc.code}; no automatic resubmission") from None
    except Exception:
        raise Block("request/response uncertain; reconcile provider before retry") from None
    if not isinstance(value, dict):
        raise Block("unexpected provider response")
    return value

def metadata(obj):
    m = obj.get("metadata", {})
    return m if isinstance(m, dict) else {}

def display_name(obj):
    return metadata(obj).get("displayName", obj.get("displayName"))

def batch_state(obj):
    state = metadata(obj).get("state") or obj.get("state", "UNKNOWN")
    # The REST API documents BATCH_STATE_*, SDKs also expose JOB_STATE_*.
    if isinstance(state, str) and state.startswith("BATCH_STATE_"):
        return "JOB_STATE_" + state.removeprefix("BATCH_STATE_")
    return state

def validate_name(obj):
    value = obj.get("name", "")
    if not re.fullmatch(r"batches/[A-Za-z0-9_-]+", value):
        raise Block("missing or malformed operation name; reconcile before retry")
    return value

def find_existing(key):
    found = []
    page_token = ""
    for _ in range(10):
        query = {"pageSize": 100}
        if page_token:
            query["pageToken"] = page_token
        page = request("batches?" + urllib.parse.urlencode(query), key)
        entries = page.get("operations", page.get("batches", []))
        if not isinstance(entries, list):
            raise Block("batch list format unknown; refusing submit")
        found.extend(x for x in entries if isinstance(x, dict) and display_name(x) == DISPLAY)
        page_token = page.get("nextPageToken", "")
        if not page_token:
            break
    else:
        raise Block("batch list pagination incomplete; refusing submit")
    if len(found) > 1:
        raise Block("duplicate canary marker; reconcile existing jobs")
    return found[0] if found else None

def payload():
    contents = [{"role": "user", "parts": [{"text": PROMPT}]}]
    config = {"maxOutputTokens": MAX_OUTPUT, "thinkingConfig": {"thinkingLevel": "LOW"},
              "responseMimeType": "application/json",
              "responseSchema": {"type": "OBJECT", "properties": {"findings": {
                  "type": "ARRAY", "items": {"type": "OBJECT", "properties": {
                      "id": {"type": "STRING"}, "type": {"type": "STRING",
                      "enum": ["NUMBER", "POLARITY"]}}, "required": ["id", "type"]}}},
                  "required": ["findings"]}}
    body = {"batch": {"displayName": DISPLAY, "inputConfig": {"requests": {"requests": [
        {"metadata": {"key": REQUEST_KEY}, "request": {"contents": contents, "generationConfig": config}}
    ]}}}}
    return contents, body

def cost_reservation(n):
    if not isinstance(n, int) or isinstance(n, bool) or not 0 < n <= 1000:
        raise Block("token count missing or exceeds one-request canary bound")
    estimate = (math.ceil(n * 1.15) + 500) * INPUT_RATE + MAX_OUTPUT * OUTPUT_RATE
    if estimate > MAX_USD:
        raise Block("one-request reserve exceeds authorization")
    return estimate

def extract_inline(obj):
    # REST operations use response.output.inlinedResponses.inlinedResponses;
    # some API revisions expose response.inlinedResponses or dest.inlinedResponses.
    response = obj.get("response") or obj.get("dest") or {}
    if not isinstance(response, dict):
        raise Block("unexpected response format")
    output = response.get("output", response)
    if not isinstance(output, dict):
        raise Block("unexpected output format")
    inline = output.get("inlinedResponses")
    if isinstance(inline, dict):
        inline = inline.get("inlinedResponses")
    if not isinstance(inline, list) or len(inline) != 1:
        raise Block("expected exactly one inline result")
    item = inline[0]
    if not isinstance(item, dict) or item.get("error"):
        raise Block("provider reported per-request failure")
    if item.get("metadata", {}).get("key", REQUEST_KEY) != REQUEST_KEY:
        raise Block("response key mismatch")
    result = item.get("response")
    if not isinstance(result, dict):
        raise Block("missing generation response")
    return result

def validate_result(obj):
    if batch_state(obj) != "JOB_STATE_SUCCEEDED" or obj.get("error"):
        raise Block("batch not succeeded")
    result = extract_inline(obj)
    candidates = result.get("candidates", [])
    if len(candidates) != 1 or candidates[0].get("finishReason") != "STOP":
        raise Block("missing complete model response")
    text = "".join(p.get("text", "") for p in candidates[0].get("content", {}).get("parts", [])
                   if not p.get("thought"))
    try:
        output = json.loads(text)
    except ValueError:
        raise Block("invalid JSON model result") from None
    if not isinstance(output, dict) or set(output) != {"findings"}:
        raise Block("unexpected result schema")
    f = output["findings"]
    if not isinstance(f, list) or len(f) != 2 or any(not isinstance(x, dict) or set(x) != {"id", "type"} for x in f):
        raise Block("wrong result shape")
    if {x["id"]: x["type"] for x in f} != EXPECTED:
        raise Block("semantic synthetic fixture failed")
    usage = result.get("usageMetadata", {})
    vals = [usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), usage.get("thoughtsTokenCount", 0)]
    if any(not isinstance(x, int) or isinstance(x, bool) or x < 0 for x in vals):
        raise Block("usage metadata missing or invalid")
    inp, out, thought = vals
    estimated = inp * INPUT_RATE + (out + thought) * OUTPUT_RATE
    if estimated > MAX_USD:
        raise Block("reported usage estimated above approved cap")
    return {"findings": f, "prompt_tokens": inp, "output_tokens": out,
            "thinking_tokens": thought, "estimated_batch_usd": estimated,
            "billing_dashboard_verified": False}

def save(out, value):
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "receipt.json.tmp"
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out / "receipt.json")
    print(json.dumps(value, ensure_ascii=False), flush=True)

def run(out, submit, poll_seconds):
    # Only the explicit one-shot workflow may set --submit. Do not use with private input.
    key = os.environ.get("GEMINI_API_KEY")
    receipt = {"canary": DISPLAY, "model": MODEL, "synthetic_only": True,
               "quality_scope": "SYNTHETIC_ENVI_ONLY_NOT_FULL_FILE_QA",
               "max_usd_estimate": MAX_USD}
    if not key:
        save(out, dict(receipt, status="BLOCK_SECRET"))
        return 2
    try:
        existing = find_existing(key)
        if existing:
            name = validate_name(existing)
            receipt["submission"] = "EXISTING_JOB_POLL_ONLY"
        elif submit:
            contents, body = payload()
            n = request(f"models/{MODEL}:countTokens", key, {"contents": contents}).get("totalTokens")
            receipt["reserved_usd_estimate"] = cost_reservation(n)
            receipt["preflight_input_tokens"] = n
            save(out, dict(receipt, status="SUBMISSION_STARTED_UNKNOWN"))
            obj = request(f"models/{MODEL}:batchGenerateContent", key, body)
            name = validate_name(obj)
            receipt["submission"] = "ONE_BATCH_REQUEST_ACCEPTED"
        else:
            raise Block("no existing canary job; poll-only, no generation")
        receipt["job_fingerprint"] = hashlib.sha256(name.encode()).hexdigest()
        expected_pin = os.environ.get("AON_EXPECTED_JOB_FINGERPRINT")
        if expected_pin and receipt["job_fingerprint"] != expected_pin:
            raise Block("existing operation fingerprint differs from authorized canary")
        save(out, dict(receipt, status="BATCH_ACCEPTED_OR_EXISTING"))
        deadline = time.monotonic() + poll_seconds
        while True:
            obj = request(name, key)
            state = batch_state(obj)
            if state == "JOB_STATE_SUCCEEDED":
                receipt.update(validate_result(obj))
                save(out, dict(receipt, status="PASS_BATCH_CANARY", provider_state=state))
                return 0
            if state in TERMINAL or obj.get("error"):
                raise Block(f"provider terminal failure: {state}")
            if state not in PENDING:
                safe_state = state if isinstance(state, str) and re.fullmatch(r"[A-Z_]{1,80}", state) else "UNRECOGNIZED"
                raise Block(f"unknown provider state {safe_state}; no retry submission")
            if time.monotonic() >= deadline:
                save(out, dict(receipt, status="WAIT_PROVIDER_NOT_PASS", provider_state=state))
                return 0
            print("Provider state:", state, flush=True)
            time.sleep(30)
    except Block as exc:
        save(out, dict(receipt, status="BLOCK_OR_UNKNOWN_NO_RESUBMIT", reason=str(exc)))
        return 2

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--poll-seconds", type=int, default=600)
    args = parser.parse_args()
    if not 0 <= args.poll_seconds <= 3600:
        parser.error("poll-seconds must be between 0 and 3600")
    raise SystemExit(run(args.out, args.submit, args.poll_seconds))
