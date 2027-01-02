"""Exact pre-cut CTC clip review; no claimed word alignment or hosted inference."""
from pathlib import Path
import json
from scoped_asr import (ScopeError, SAFE_NAME, read_pinned, sha_bytes, sha_file,
                        utf16_slice, duration, valid_window, decode_clip, SR)

MAX_CLIP_SEC = 30

def run_ctc_clips(manifest_path, output_root, recognize, model_receipt, repo_root,
                  decode=decode_clip, measure=duration):
    """One independently authorized, exact PCM-pinned interval per job.
    CTC text is never passed as a prompt, aligned, or assigned a word clock.
    Default evidence is metadata only; private clip text requires explicit approval.
    """
    path = Path(manifest_path).expanduser().resolve(strict=True)
    out = Path(output_root).expanduser().resolve()
    repo = Path(repo_root).resolve()
    if any(p == repo or repo in p.parents for p in (path, out)):
        raise ScopeError("Private manifest/output must be outside repository")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("approval") != "PRIVATE_EXACT_CLIP_MACHINE_REVIEW_ONLY":
        raise ScopeError("Explicit exact clip authorization required")
    jobs = manifest.get("clips")
    if not isinstance(jobs, list) or not jobs:
        raise ScopeError("No approved clips")
    names = set()
    results = []
    for job in jobs:
        name = job.get("job_id")
        if not isinstance(name, str) or not SAFE_NAME.fullmatch(name) or name in names:
            raise ScopeError("Duplicate or unsafe clip identifier")
        names.add(name)
        audio = read_pinned(job["audio_path"], job["audio_sha256"])
        raw = read_pinned(job["raw_path"], job["raw_sha256"], text=True)
        fragment = utf16_slice(raw, *job["source_range_utf16"])
        if sha_bytes(fragment.encode("utf-8")) != job["source_sha256"]:
            raise ScopeError("Source span SHA mismatch")
        del raw, fragment
        a, b = valid_window(job["approved_clip_sec"], measure(audio))
        if b-a > MAX_CLIP_SEC:
            raise ScopeError("CPU clip exceeds 30-second maximum")
        retain = job.get("retain_clip_text", False)
        if type(retain) is not bool:
            raise ScopeError("Private text retention flag must be boolean")
        expected = {"audio_sha256": job["audio_sha256"], "raw_sha256": job["raw_sha256"],
                    "source_range_utf16": job["source_range_utf16"],
                    "source_sha256": job["source_sha256"],
                    "approved_clip_sec": [a, b], "decoded_pcm_sha256": job["decoded_pcm_sha256"],
                    "retain_clip_text": retain, "model": model_receipt, "word_timestamps": False,
                    "machine_locator_sec": None, "audio_pass": False, "role_pass": False,
                    "rights_pass": False, "tts_pass": False, "publication_pass": False}
        out.mkdir(parents=True, exist_ok=True, mode=0o700)
        receipt_path = out / (name + ".ctc.receipt.json")
        transcript_path = out / (name + ".ctc.private.txt")
        if receipt_path.exists() or transcript_path.exists():
            if not receipt_path.is_file():
                raise ScopeError("Partial CTC receipt; no overwrite")
            old = json.loads(receipt_path.read_text(encoding="utf-8"))
            if any(old.get(k) != v for k,v in expected.items()):
                raise ScopeError("CTC checkpoint mismatch; no overwrite")
            if retain != transcript_path.is_file():
                raise ScopeError("CTC checkpoint text retention mismatch")
            if retain and sha_file(transcript_path) != old.get("text_sha256"):
                raise ScopeError("CTC checkpoint text SHA mismatch")
            results.append(old)
            continue
        pcm = decode(audio, a, b)
        if not pcm or len(pcm)%4 or abs(len(pcm)/(4*SR)-(b-a)) > .02:
            raise ScopeError("Decoded PCM clip duration mismatch")
        if sha_bytes(pcm) != job["decoded_pcm_sha256"] or sha_file(audio) != job["audio_sha256"]:
            raise ScopeError("Exact private PCM/audio SHA mismatch")
        text = recognize(pcm)  # blind: no source, prompt, candidate or timestamps
        del pcm
        if type(text) is not str:
            raise ScopeError("CTC engine must return text only, never timestamps")
        data = text.encode("utf-8")
        receipt = dict(expected, status="MACHINE_CLIP_TEXT_OWNER_REVIEW" if text.strip() else
                       "NO_MACHINE_TEXT_NOT_NO_SPEECH", text_sha256=sha_bytes(data),
                       text_utf8_bytes=len(data), text_codepoints=len(text))
        if retain:
            with transcript_path.open("xb") as stream:
                stream.write(data)
            if sha_file(transcript_path) != receipt["text_sha256"]:
                raise ScopeError("Private result hash mismatch")
        with receipt_path.open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, sort_keys=True)
        results.append(receipt)
        del text, data
    return results
