"""Private queue driver for the existing one-clip submit_once adapter.

Read/collect by default. No provider code or secrets in this module. Never
reconstruct a clip or send a whole source. Existing receipts are never retried.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
import re
import sys
import wave
from pathlib import Path
from collections import Counter

import compare_asr_receipts as cmp

VERSION = 1
OWNER = "OWNER_APPROVED_ORDINARY_LECTURE"
APPROVAL = "PRIVATE_MACHINE_REVIEW_ONLY"
SHA = re.compile(r"[0-9a-f]{64}")
KEY = re.compile(r"[A-Za-z0-9_-]{1,100}")
TERMINAL = {"PROCESSED", "SAVED", "COMPLETED", "REVIEWED", "OWNER_RESOLVED"}
NEW = "READY_APPROVED_MISSING_SCRIBE"
NO_FLAGS = {"audio_pass":False,"role_pass":False,"rights_pass":False,
            "tts_pass":False,"publication_pass":False,"training_eligible":False}

class Hold(ValueError):
    pass

def digest(b):
    return hashlib.sha256(b).hexdigest()

def canonical(o):
    return (json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",",":"), allow_nan=False)+"\n").encode()

def sha_field(s):
    if not isinstance(s,str) or not SHA.fullmatch(s) or s=="0"*64:
        raise Hold("MISSING_OR_INVALID_SHA")
    return s

def safe_private(path):
    return cmp.external_path(path)

def bound(root, rel):
    if not isinstance(rel,str) or not rel.strip():
        raise Hold("MISSING_PRIVATE_RELATIVE_PATH")
    root=safe_private(root)
    p=(root/rel).resolve()
    if p==root or root not in p.parents:
        raise Hold("PRIVATE_PATH_OUTSIDE_ROOT")
    return p

def read_bytes(path, expected):
    b=path.read_bytes()
    if digest(b)!=sha_field(expected):
        raise Hold("BYTE_SHA_MISMATCH")
    return b

def load_json(path, expected=None):
    b=path.read_bytes() if expected is None else read_bytes(path,expected)
    x=json.loads(b)
    if not isinstance(x,dict):
        raise Hold("INVALID_JSON")
    return x

def atomic_new(path, payload):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with path.open("xb") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    if path.read_bytes()!=payload:
        raise Hold("CHECKPOINT_READBACK_MISMATCH")

def truth(s):
    return str(s).strip().upper() in {"TRUE","YES","1"}

def read_csv(path):
    with safe_private(path).open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        if not reader.fieldnames or len(reader.fieldnames)!=len(set(reader.fieldnames)):
            raise Hold("INVALID_CSV_HEADER")
        rows=list(reader)
    ids=set()
    for r in rows:
        k=r.get("target_id")
        if not k or not KEY.fullmatch(k) or k in ids:
            raise Hold("DUPLICATE_OR_INVALID_TARGET_ID")
        ids.add(k)
    return rows

def parse_clip(r):
    try:
        a,b=float(r.get("clip_start_s","")),float(r.get("clip_end_s",""))
    except ValueError:
        raise Hold("INVALID_CLIP_INTERVAL")
    if not math.isfinite(a) or not math.isfinite(b) or not 0<=a<b or b-a>15:
        raise Hold("INVALID_OR_TOO_LONG_CLIP_INTERVAL")
    return a,b

def scope(r):
    if r.get("scope_status")!=OWNER or not truth(r.get("owner_approved")):
        raise Hold("UNAPPROVED_SCOPE")
    if r.get("holds","").strip() not in {"","[]"}:
        raise Hold("SCOPE_HOLD")
    if not r.get("raw_locator","").strip() or not r.get("source_id","").strip():
        raise Hold("MISSING_SOURCE_LOCATOR")

def receipt_reference(r):
    return bool(r.get("scribe_receipt_id","").strip() or r.get("scribe_receipt_path","").strip()
                or r.get("scribe_receipt_sha256","").strip())

def owner_decision(r):
    note=r.get("owner_resolution","").strip()
    return (r.get("processing_state","").strip().upper()=="OWNER_RESOLVED" or
            bool(note and not note.upper().startswith(("NONE","UNKNOWN","NOT_"))))

def existing_record(r):
    # A historical reference alone is a protective no-retry fact, not PASS.
    return receipt_reference(r) or r.get("processing_state","").strip().upper() in TERMINAL

def receipt_job(r,a,b):
    return {"source_id":r["source_id"],"source_sha256":sha_field(r["source_sha256"]),
            "clip_sha256":sha_field(r["clip_sha256"]),"absolute_source_sec":[a,b]}

def validate_scribe(path,r,a,b, expected=None):
    d=load_json(path,expected)
    cmp.scribe_words(d,receipt_job(r,a,b),(a,b))
    return digest(path.read_bytes()),d

def validate_tiny(path,r,a,b):
    p=sha_field(r["tiny_receipt_sha256"])
    d=load_json(path,p)
    # Before external Scribe: exact same physical WAV and bounded validated local clocks.
    _,exact=cmp.tiny_windows(d,receipt_job(r,a,b),(a,b))
    if not exact:
        raise Hold("NEED_EXACT_SAME_WAV_LOCAL_TINY")
    return p

def wav_guard(path,a,b,r):
    raw=read_bytes(path,r["clip_sha256"])
    with wave.open(str(path),"rb") as w:
        rate=w.getframerate()
        if (w.getnchannels(),w.getsampwidth(),rate,w.getcomptype())!=(1,2,16000,"NONE"):
            raise Hold("EXPECTED_MONO_PCM_16K_16BIT_WAV")
        actual=w.getnframes()/rate
    if abs(actual-(b-a))>.025:
        raise Hold("WAV_DURATION_MISMATCH")
    if len(raw)>600000:
        raise Hold("CLIP_TOO_LARGE")
    return len(raw)

def prior_clip_sha(output_root):
    """Existing adapter receipts/reservations prevent new fingerprints.
    Malformed/unknown historical attempt records hold the new run globally.
    """
    found=set()
    files=list(output_root.glob("AON_ELEVEN_*.json"))
    attempts=output_root/"AON_ElevenLabs_attempts_PRIVATE"
    if attempts.exists():
        files+=list(attempts.glob("*.json"))
    for p in files:
        try:
            x=load_json(p)
            rec=x.get("receipt",x.get("meta",x))
            h=rec.get("clip_sha256") or x.get("clip_sha256")
            found.add(sha_field(h))
        except (Hold,OSError,ValueError,TypeError):
            raise Hold("HISTORICAL_PROVIDER_LEDGER_UNREADABLE")
    return found

def make_meta(r,a,b,clip_bytes,out):
    try:
        size=int(r["source_bytes"])
        duration=float(r["source_duration_s"])
    except (KeyError,ValueError):
        raise Hold("MISSING_SOURCE_SIZE_DURATION")
    if size<=0 or not math.isfinite(duration) or not b<=duration:
        raise Hold("INVALID_SOURCE_SIZE_DURATION")
    return {"source_id":r["source_id"],"source_sha256":r["source_sha256"],
            "source_bytes":size,"source_duration_s":duration,
            "scope_label":r["target_id"]+" "+r["raw_locator"],
            "scope_receipt":r["scope_receipt"],
            "start_s":a,"end_s":b,"clip_duration_s":b-a,
            "clip_bytes":clip_bytes,"clip_sha256":r["clip_sha256"],
            "model_id":"scribe_v3","language":"mya","time_basis":"physical clip; add source start once",
            "retention_mode":"APPROVED_PROVIDER_STORAGE","output_dir":str(out),
            "gate":"MACHINE_EVIDENCE_ONLY_NO_AUDIO_PASS"}

def quota_guard(adapter, seconds, credit_per_second, reserve_credits):
    """The existing private adapter wraps its verified quota GET.
    Return explicit remaining credits, overage false, paid-extension false.
    Unknown schema/config never defaults to permissive.
    """
    if not hasattr(adapter,"quota_snapshot"):
        raise Hold("ADAPTER_QUOTA_GUARD_REQUIRED")
    q=adapter.quota_snapshot()
    if (not isinstance(q,dict) or q.get("allow_overage") is not False
            or q.get("allow_extension") is not False
            or q.get("tier")!="free"
            or type(q.get("remaining_credits")) not in (int,float)
            or not math.isfinite(q["remaining_credits"])):
        raise Hold("QUOTA_OR_OVERAGE_UNKNOWN")
    if q["remaining_credits"] < math.ceil(seconds*credit_per_second)+reserve_credits:
        raise Hold("INSUFFICIENT_APPROVED_QUOTA")

def receipt_for_clip(out, r,a,b):
    hits=[]
    for p in out.glob("AON_ELEVEN_*.json"):
        x=load_json(p)
        if x.get("receipt",{}).get("clip_sha256")==r["clip_sha256"]:
            h,_=validate_scribe(p,r,a,b)
            hits.append((p,h))
    if len(hits)!=1:
        raise Hold("MISSING_OR_AMBIGUOUS_PROVIDER_RECEIPT")
    return hits[0]

def _run_queue(queue_csv, private_root, output_dir, *, adapter=None, execute=False,
              max_jobs=0, max_seconds=0, credit_per_second=0, reserve_credits=0,
              context_csv=None, deepseek_adapter=None, deepseek_execute=False,
              max_deepseek_jobs=0):
    root=safe_private(private_root)
    out=safe_private(output_dir)
    if root!=out and root not in out.parents:
        raise Hold("OUTPUT_NOT_IN_PRIVATE_ROOT")
    out.mkdir(parents=True,exist_ok=True,mode=0o700)
    state=out/"bulk_queue_attempts"
    rows=read_csv(queue_csv)
    contexts={r["target_id"]:r for r in read_csv(context_csv)} if context_csv else {}
    if set(contexts)-{r["target_id"] for r in rows}:
        raise Hold("CONTEXT_TARGET_NOT_IN_QUEUE")
    if execute and (adapter is None or not hasattr(adapter,"submit_once")
                    or not all(type(x) in (int,float) and math.isfinite(x) and x>0
                               for x in (max_jobs,max_seconds,credit_per_second))
                    or type(max_jobs) is not int or type(reserve_credits) not in (int,float)
                    or not math.isfinite(reserve_credits) or reserve_credits<0):
        raise Hold("EXPLICIT_ADAPTER_AND_POSITIVE_CAPS_REQUIRED")
    if deepseek_execute and (deepseek_adapter is None or not hasattr(deepseek_adapter,"review_once")
                            or type(max_deepseek_jobs) is not int or max_deepseek_jobs<=0
                            or getattr(deepseek_adapter,"hard_token_cap",0)<=0
                            or getattr(deepseek_adapter,"hard_cost_cap_usd",0)<=0):
        raise Hold("EXPLICIT_DEEPSEEK_ADAPTER_AND_CAP_REQUIRED")
    # Lifetime reservations prevent ambiguous interruption from replenishing cap.
    used_jobs=0; used_seconds=0.0; text_jobs=0
    if state.exists():
        for p in state.glob("*.reserved.json"):
            q=load_json(p)
            if q.get("kind")=="scribe":
                used_jobs+=1; used_seconds+=float(q["seconds"])
            elif q.get("kind")=="text": text_jobs+=1
            else: raise Hold("UNKNOWN_RESERVATION")
    prior=prior_clip_sha(out) if execute else set()
    historical={r.get("clip_sha256") for r in rows if existing_record(r) or owner_decision(r) or r.get("processing_state","").upper()=="HOLD"}
    seen=set(); report=[]
    def record(row):
        raw=canonical(row)
        folder=out/"queue_checkpoints"; folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        cmp.checkpoint(folder/(row["target_id"]+"-"+digest(raw)+".json"),raw)
        report.append(row)
    for r in rows:
        item={"target_id":r["target_id"],"status":"HOLD","reason":"","scribe_receipt_path":"",
              "scribe_receipt_sha256":"","compare_status":"NOT_RUN","deepseek_status":"NOT_RUN",**NO_FLAGS}
        try:
            if not receipt_reference(r) and owner_decision(r):
                item.update(status="SKIP_OWNER",reason="OWNER_DECISION_NOT_REPROCESSED")
                record(item);continue
            if existing_record(r):
                item.update(status="SKIP_EXISTING",reason="HISTORICAL_RECORD_NO_RETRY")
                if r.get("scribe_receipt_path","").strip() and r.get("scribe_receipt_sha256","").strip():
                    a,b=parse_clip(r)
                    p=bound(root,r["scribe_receipt_path"])
                    if p.is_file():
                        h,_=validate_scribe(p,r,a,b,r["scribe_receipt_sha256"])
                        item.update(reason="EXISTING_RECEIPT_VALIDATED_NO_RETRY",scribe_receipt_path=str(p),
                                    scribe_receipt_sha256=h)
                    else:
                        sha_field(r["scribe_receipt_sha256"])
                        item["reason"]="EXISTING_REFERENCE_NO_LOCAL_READBACK_NO_RETRY"
                record(item);continue
            if r.get("processing_state","").upper()!=NEW:
                raise Hold("NOT_APPROVED_NEW_MISSING_TASK")
            scope(r); a,b=parse_clip(r)
            clip_sha=sha_field(r["clip_sha256"]);sha_field(r["source_sha256"])
            if clip_sha in historical: raise Hold("HISTORICAL_OR_HELD_PHYSICAL_CLIP_NO_RETRY")
            if clip_sha in seen: raise Hold("DUPLICATE_PHYSICAL_CLIP_IN_QUEUE")
            seen.add(clip_sha)
            token=digest(canonical({"kind":"scribe","source_sha256":r["source_sha256"],"clip_sha256":clip_sha}))
            reserve=state/(token+".reserved.json")
            if reserve.exists() or clip_sha in prior:
                # Collect actual receipt if it arrived after an interrupted request.
                try:
                    p,h=receipt_for_clip(out,r,a,b)
                    item.update(status="SKIP_EXISTING",reason="RECOVERED_PROVIDER_RECEIPT_NO_RETRY",
                                scribe_receipt_path=str(p),scribe_receipt_sha256=h)
                except (Hold,cmp.ReviewError,OSError,TypeError,ValueError):
                    item.update(status="HOLD",reason="PRIOR_ATTEMPT_OR_RESERVATION_NO_RETRY")
                record(item);continue
            clip=bound(root,r.get("clip_file_name",""))
            tiny=bound(root,r.get("tiny_receipt_path",""))
            tiny_sha=validate_tiny(tiny,r,a,b)
            size=wav_guard(clip,a,b,r)
            if not r.get("scope_receipt","").strip(): raise Hold("MISSING_SCOPE_RECEIPT")
            meta=make_meta(r,a,b,size,out)
            if not execute:
                item.update(status="READY_DRY_RUN",reason="ALL_LOCAL_PINS_VALID_NO_POST")
            else:
                if used_jobs+1>max_jobs or used_seconds+b-a>max_seconds:
                    raise Hold("APPROVED_CAP_EXHAUSTED")
                quota_guard(adapter,b-a,credit_per_second,reserve_credits)
                atomic_new(reserve,canonical({"kind":"scribe","target_id":r["target_id"],
                           "source_sha256":r["source_sha256"],"clip_sha256":clip_sha,
                           "seconds":b-a,"tiny_sha256":tiny_sha,"meta_sha256":digest(canonical(meta)),
                           "state":"RESERVED_BEFORE_POST_NO_AUTORETRY"}))
                used_jobs+=1;used_seconds+=b-a;prior.add(clip_sha)
                # Exactly one existing adapter call. Never retry exceptions.
                adapter.submit_once(clip,out,meta)
                path,h=receipt_for_clip(out,r,a,b)
                atomic_new(state/(token+".collected.json"),canonical({"receipt_sha256":h,"state":"COLLECTED"}))
                item.update(status="COLLECTED",reason="MACHINE_EVIDENCE_ONLY",scribe_receipt_path=str(path),
                            scribe_receipt_sha256=h)
                # Reuse PR26 comparator only with explicit target specification; no guess.
                target_path=r.get("compare_target_path","").strip()
                if target_path:
                    spec=load_json(bound(root,target_path),r.get("compare_target_sha256"))
                    if set(spec)!={"target"}:
                        raise Hold("INVALID_COMPARE_TARGET_SPEC")
                    job={"target_id":r["target_id"],"target_locator":r["raw_locator"],
                         **receipt_job(r,a,b),"scope_status":OWNER,"holds":[],"target":spec["target"],
                         "receipts":{"tiny":{"path":str(tiny),"sha256":tiny_sha},
                                     "scribe":{"path":str(path),"sha256":h}}}
                    compared=cmp.result(job,root)
                    atomic_new(state/(token+".comparison.json"),canonical(compared))
                    item["compare_status"]=compared["status"]
                # DeepSeek lexical-only is intentionally a separate explicit
                # private text queue; never send context automatically because ASR differs.
                if r["target_id"] in contexts:
                    item["deepseek_status"]="TEXT_QUEUE_READY_REQUIRES_EXPLICIT_TEXT_RUN"
        except (Hold,cmp.ReviewError,OSError,TypeError,ValueError,KeyError,RuntimeError) as e:
            item.update(status="HOLD",reason=str(e) if isinstance(e,(Hold,cmp.ReviewError)) else "BLOCKED_OR_AMBIGUOUS_NO_RETRY")
        record(item)
    # Review only separately approved bounded textual contexts after Scribe receipt exists.
    byid={r["target_id"]:r for r in rows}
    for item in report:
        c=contexts.get(item["target_id"]);r=byid[item["target_id"]]
        if not c:continue
        if (c.get("deepseek_receipt_id","").strip() or c.get("deepseek_receipt_path","").strip() or c.get("deepseek_receipt_sha256","").strip()
                or c.get("processing_state","").strip().upper()!="READY_APPROVED_MISSING_DEEPSEEK"):
            item["deepseek_status"]="SKIP_TEXT_EXISTING_OR_NOT_EXPLICITLY_READY"
            continue
        if not deepseek_execute:
            item["deepseek_status"]="TEXT_DRY_RUN_NO_POST"
            continue
        try:
            if item["status"]=="SKIP_OWNER" or not item["scribe_receipt_sha256"]:
                raise Hold("TEXT_REQUIRES_ACTUAL_VALIDATED_SCRIBE_RECEIPT")
            if (c.get("scope_status")!=OWNER or not truth(c.get("owner_approved"))
                    or c.get("uncertainty_kind") not in {"LEXICAL","PALI","MEANING"}
                    or c.get("holds","").strip() not in {"","[]"}):
                raise Hold("TEXT_SCOPE_NOT_APPROVED_OR_NUMERIC_AUDIO_DISPUTE")
            fields=("raw_excerpt","tiny_excerpt","scribe_excerpt","before_context","after_context")
            payload={k:c.get(k,"") for k in fields}
            if any(not payload[k].strip() for k in fields[:3]) or len(canonical(payload))>6000:
                raise Hold("TEXT_CONTEXT_MISSING_OR_TOO_LARGE")
            ph=digest(canonical(payload))
            if ph!=sha_field(c.get("context_sha256")) or c.get("scribe_receipt_sha256")!=item["scribe_receipt_sha256"]:
                raise Hold("TEXT_CONTEXT_OR_RECEIPT_PIN_MISMATCH")
            tk=digest(canonical({"kind":"text","source_sha256":r["source_sha256"],
                                 "clip_sha256":r["clip_sha256"]}))
            # One paid text review per physical target clip; editing context or
            # target ID may not replenish a failed/ambiguous attempt.
            for old in state.glob("*.reserved.json"):
                old_r=load_json(old)
                if old_r.get("kind")=="text" and (old_r.get("clip_sha256") is None or
                        (old_r.get("source_sha256"),old_r.get("clip_sha256")) == (r["source_sha256"],r["clip_sha256"])):
                    raise Hold("PRIOR_TEXT_ATTEMPT_NO_RETRY")
            rp=state/(tk+".reserved.json")
            if rp.exists(): raise Hold("PRIOR_TEXT_ATTEMPT_NO_RETRY")
            if text_jobs+1>max_deepseek_jobs: raise Hold("TEXT_APPROVED_CAP_EXHAUSTED")
            atomic_new(rp,canonical({"kind":"text","context_sha256":ph,"source_sha256":r["source_sha256"],
                                   "clip_sha256":r["clip_sha256"],"target_id":r["target_id"],
                                   "state":"RESERVED_BEFORE_POST_NO_AUTORETRY"}))
            text_jobs+=1
            # Adapter must have its own hard token/cost cap; only bounded excerpts,
            # no source id, Drive id, path, audio or account data sent.
            result=deepseek_adapter.review_once(payload,{"instruction":"Lexical meaning only; no acoustic/numeric adjudication; keep uncertainty."})
            if not isinstance(result,dict):raise Hold("TEXT_RESULT_INVALID")
            atomic_new(state/(tk+".collected.json"),canonical({"state":"TEXT_ONLY_NOT_AUDIO_PASS","result":result}))
            item["deepseek_status"]="COLLECTED_TEXT_ONLY"
        except (Hold,cmp.ReviewError,OSError,TypeError,ValueError,KeyError,RuntimeError) as e:
            item["deepseek_status"]=str(e) if isinstance(e,(Hold,cmp.ReviewError)) else "TEXT_HOLD_NO_RETRY"
    if contexts:
        for row in report:
            raw=canonical(row)
            cmp.checkpoint(out/"queue_checkpoints"/(row["target_id"]+"-"+digest(raw)+".json"),raw)
    summary={"schema_version":VERSION,"queue_sha256":digest(safe_private(queue_csv).read_bytes()),
             "counts":dict(Counter(r["status"] for r in report)),
             "text_counts":dict(Counter(r["deepseek_status"] for r in report if r["deepseek_status"]!="NOT_RUN")),
             "targets":report}
    raw=canonical(summary); base=out/("bulk-summary-"+digest(raw))
    cmp.checkpoint(base.with_suffix(".json"),raw)
    import io
    buf=io.StringIO(newline="")
    writer=csv.DictWriter(buf,fieldnames=list(report[0]) if report else ["target_id","status"])
    writer.writeheader()
    for r in report:
        writer.writerow({k:("'"+v if isinstance(v,str) and v.startswith(("=","+","-","@","\t","\r")) else v)
                         for k,v in r.items()})
    cmp.checkpoint(base.with_suffix(".csv"),buf.getvalue().encode())
    return summary

def run_queue(queue_csv, private_root, output_dir, **kwargs):
    """Serialize all live dispatch/cap accounting in the existing output ledger.
    A crashed run leaves a stale lock; an operator must audit before clearing.
    Dry/collect never obtains a provider writer lock.
    """
    if not (kwargs.get("execute") or kwargs.get("deepseek_execute")):
        return _run_queue(queue_csv,private_root,output_dir,**kwargs)
    root=safe_private(private_root); out=safe_private(output_dir)
    if root!=out and root not in out.parents:
        raise Hold("OUTPUT_NOT_IN_PRIVATE_ROOT")
    out.mkdir(parents=True,exist_ok=True,mode=0o700)
    lock=out/"bulk_queue_live.lock"
    payload=canonical({"state":"EXCLUSIVE_LIVE_RUN","queue_sha256":digest(safe_private(queue_csv).read_bytes()),
                       "process_id":os.getpid(),"manual_audit_if_stale":True})
    try:
        atomic_new(lock,payload)
    except FileExistsError:
        raise Hold("ANOTHER_OR_STALE_LIVE_RUN_NO_POST")
    result=_run_queue(queue_csv,private_root,output_dir,**kwargs)
    # Only a clean return is released; every ambiguous attempt already has an
    # immutable reservation. Any unexpected exception leaves an audit lock.
    if lock.read_bytes()!=payload:
        raise Hold("LIVE_LOCK_CHANGED_NO_RELEASE")
    lock.unlink()
    return result


def load_adapter(path, expected_sha):
    # Only operator-pinned private adapter; never read or print source/credentials.
    p=safe_private(path)
    read_bytes(p,expected_sha)
    spec=importlib.util.spec_from_file_location("private_provider_adapter",p)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queue_csv")
    parser.add_argument("private_root")
    parser.add_argument("output_dir")
    args=parser.parse_args()
    try:
        r=run_queue(args.queue_csv,args.private_root,args.output_dir)
        print(json.dumps(r["counts"],sort_keys=True))
    except (Hold,cmp.ReviewError,OSError,ValueError,TypeError):
        print("QUEUE_BLOCKED",file=sys.stderr);return 2
    return 0

if __name__=="__main__":
    raise SystemExit(main())
