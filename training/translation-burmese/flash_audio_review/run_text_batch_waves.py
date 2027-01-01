#!/usr/bin/env python3
"""Private, restartable sequential Batch QA waves with a cumulative budget.
Never calls Standard/Flex, never re-submits an ambiguous operation, never
turns a model screen into release approval. Data/receipts remain private.
"""
import argparse
import math
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from aon_batch_text_review import (Block, audit_out, build_plan, save_plan,
                                   sha, read_json, write_json, submit, poll)

PIN=re.compile(r"[a-f0-9]{64}")

def queue_data(manifest):
    p=Path(manifest).resolve()
    root=p.parent
    data=read_json(p)
    if not isinstance(data,dict) or not {"waves"}<=set(data)<={"waves","prior_accepted"} or not isinstance(data["waves"],list) or not data["waves"]:
        raise Block("invalid private wave queue")
    def pinned_path(spec,field):
        if not isinstance(spec,dict) or set(spec)!={field,"sha256"} or not isinstance(spec[field],str) or not isinstance(spec["sha256"],str) or not PIN.fullmatch(spec["sha256"]):
            raise Block("invalid or missing relative path and SHA256 pin")
        x=Path(spec[field])
        if x.is_absolute() or ".." in x.parts:
            raise Block("manifest must stay in private queue folder")
        f=(root/x).resolve()
        if not f.is_relative_to(root) or sha(f.read_bytes())!=spec["sha256"]:
            raise Block("queue input SHA256 mismatch")
        return f
    seen=set();specs=[]
    for spec in data["waves"]:
        f=pinned_path(spec,"manifest")
        if f in seen:raise Block("duplicate wave manifest")
        seen.add(f);specs.append(f)
    prior=None
    if "prior_accepted" in data:
        spec=data["prior_accepted"]
        f=pinned_path(spec,"path")
        # Validate schema and content now, not after spending money.
        from compile_text_batch_waves import csv_read, PRIOR_FIELDS, key
        prior_rows=csv_read(f,PRIOR_FIELDS)
        accepted={}
        for row in prior_rows:
            k=(*key(row),row["target_lang"],row["before"])
            if row["target_lang"] not in ("EN","VI") or not row["before"] or not row["after"]:
                raise Block("invalid prior accepted delta")
            if k in accepted and accepted[k]!=row["after"]:raise Block("conflicting prior accepted deltas")
            accepted[k]=row["after"]
        prior=(f,spec["sha256"])
    return specs,prior

def wave_specs(manifest):
    """Backward-compatible read-only helper."""
    return queue_data(manifest)[0]

def private_exact_copy(source,target,pin):
    data=Path(source).read_bytes()
    if sha(data)!=pin:raise Block("private copied artifact pin mismatch")
    if target.exists():
        if sha(target.read_bytes())!=pin:raise Block("existing private copy mismatch")
        return
    fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(data);f.flush();os.fsync(f.fileno())
    if sha(target.read_bytes())!=pin:raise Block("private copy readback SHA256 mismatch")

def completed_manifest(root,compiled,prior):
    out={"waves":compiled}
    if prior is not None:
        f,pin=prior
        name="prior_accepted_"+pin+".csv"
        private_exact_copy(f,root/name,pin)
        out["prior_accepted"]={"path":name,"sha256":pin}
    old=root/"completed_waves.json"
    if old.exists() and read_json(old).get("prior_accepted")!=out.get("prior_accepted"):
        raise Block("prior input changed in existing queue; use separately pinned offline compiler")
    write_json(old,out)
    return old

def approve_next(args,previous,next_plan,target):
    """One explicit pinned review receipt per new wave, never a model self-approval."""
    digest=getattr(args,"approve_next_wave",None)
    path=getattr(args,"quality_receipt",None)
    pin=getattr(args,"quality_receipt_sha256",None)
    if not any(x is not None for x in (digest,path,pin)):
        return False
    if not isinstance(digest,str) or not PIN.fullmatch(digest) or digest!=previous["summary_sha256"]:
        raise Block("approval must pin exact immediately preceding wave summary")
    if path is None or not isinstance(pin,str) or not PIN.fullmatch(pin):
        raise Block("pinned independent quality receipt missing")
    data=Path(path).read_bytes()
    if sha(data)!=pin:raise Block("quality receipt SHA256 mismatch")
    r=read_json(path)
    if not isinstance(r,dict) or r.get("decision")!="APPROVE_NEXT_WAVE" or r.get("reviewed_summary_sha256")!=digest or r.get("reviewed_plan_sha256")!=previous["plan_sha256"] or r.get("next_wave_plan_sha256")!=next_plan["plan_sha256"]:
        raise Block("quality approval identity/decision mismatch")
    if r.get("quality_checked") is not True or r.get("cost_checked") is not True or not isinstance(r.get("reviewer"),str) or not r["reviewer"].strip() or not isinstance(r.get("notes"),str) or not r["notes"].strip():
        raise Block("independent quality and cost review assertions missing")
    # Preserve exact evidence bytes and pin before submission. Reviewer identity is asserted, not authenticated by code.
    private_exact_copy(Path(path),target/"next_wave_approval_receipt.json",pin)
    write_json(target/"next_wave_approval.json",{"receipt_sha256":pin,"reviewed_summary_sha256":digest,
                "reviewed_plan_sha256":previous["plan_sha256"],"next_wave_plan_sha256":next_plan["plan_sha256"],
                "reviewer_identity_authenticated_by_code":False})
    return True

def summarize_usage(out):
    info=read_json(out/"summary.json")
    if info.get("status")!="MODEL_SCREEN_COMPLETE_NOT_RELEASE" or info.get("audio_status")!="NOT_CERTIFIED":
        raise Block("wave result is not a completed model screen")
    if info.get("usage_known")!=info.get("requests") or info.get("estimated_batch_usd") is None:
        raise Block("unknown usage; no next wave")
    # Usage accounting must survive invalid or truncated model outputs.
    # Quality gate is applied only after compiling and recording completed spend.
    pins=info.get("compiled_sha256",{})
    for filename in ("review_progress.csv","candidate_findings.csv"):
        if sha((out/filename).read_bytes())!=pins.get(filename):
            raise Block("compiled artifact hash mismatch")
    n=0; cost=0.
    paths=list((out/"receipts").glob("P*.json"))
    if len(paths)!=info.get("requests"):raise Block("receipt count mismatch")
    for p in paths:
        v=read_json(p).get("usage",{})
        z=[v.get(k) for k in ("prompt_tokens","output_tokens","thinking_tokens")]
        if any(type(i) is not int or i<0 for i in z):raise Block("unknown usage tokens")
        amount=v.get("estimated_batch_usd")
        if not isinstance(amount,(int,float)) or not math.isfinite(amount) or amount<0:
            raise Block("unknown receipt cost")
        n+=sum(z);cost+=amount
    usd=info["estimated_batch_usd"]
    if not isinstance(usd,(int,float)) or not math.isfinite(usd) or usd<0:raise Block("unknown cost")
    if abs(cost-usd)>1e-9:raise Block("aggregate receipt cost mismatch")
    return n,usd,info

def run(args):
    root=audit_out(args.out);root.mkdir(parents=True,exist_ok=True)
    if not args.approve_batch or args.max_usd_total<=0 or not math.isfinite(args.max_usd_total) or args.max_total_tokens<=0 or args.max_requests_per_wave<=0:
        raise Block("explicit batch and total budget required")
    specs,prior=queue_data(args.queue)
    # Fail before any paid work if an existing completed manifest has a different prior input.
    old=root/"completed_waves.json"
    expected_prior={"path":"prior_accepted_"+prior[1]+".csv","sha256":prior[1]} if prior else None
    if old.exists() and read_json(old).get("prior_accepted")!=expected_prior:
        raise Block("prior input changed in existing queue")
    if prior:private_exact_copy(prior[0],root/expected_prior["path"],prior[1])
    plans=[];all_keys=set()
    for i,p in enumerate(specs,1):
        plan,batch,_=build_plan(p,args.reference_dir,args.max_output_tokens,getattr(args,"thinking_level","MEDIUM"))
        if set(plan["inputs"])&all_keys:raise Block("duplicate talk/span across planned waves")
        all_keys.update(plan["inputs"])
        if plan["requests"]>args.max_requests_per_wave:raise Block("wave request cap exceeded")
        target=root/f"wave_{i:03d}"
        save_plan(target,plan,batch);plans.append((p,plan,target))
    spent=0.;tokens=0;compiled=[]
    approval_consumed=False
    for p,plan,target in plans:
        if (target/"summary.json").exists():
            t,u,s=summarize_usage(target)
        else:
            resume=(target/"state.json").exists() or (target/"submit.lock").exists()
            if not resume:
                if compiled:
                    # Default after each successful pilot/wave is STOP, user review, pin exact receipt, then continue.
                    approved=False
                    if not approval_consumed:
                        approved=approve_next(args,compiled[-1],plan,target)
                    if not approved:
                        write_json(root/"queue_status.json",{"status":"WAIT_INDEPENDENT_QUALITY_COST_APPROVAL_NOT_RELEASE",
                            "completed_waves":len(compiled),"total_waves":len(plans),
                            "estimated_completed_usd":spent,"tokens_completed":tokens,
                            "required_reviewed_summary_sha256":compiled[-1]["summary_sha256"],
                            "required_reviewed_plan_sha256":compiled[-1]["plan_sha256"],
                            "next_wave_plan_sha256":plan["plan_sha256"]})
                        print("WAIT: independent quality and cost approval required before next wave.",flush=True)
                        return 0
                    approval_consumed=True
                remaining=args.max_usd_total-spent;token_remaining=args.max_total_tokens-tokens
                if remaining<=0 or token_remaining<=0:raise Block("cumulative budget exhausted")
                submit(SimpleNamespace(manifest=p,reference_dir=args.reference_dir,out=target,
                    max_output_tokens=args.max_output_tokens,thinking_level=getattr(args,"thinking_level","MEDIUM"),max_requests=args.max_requests_per_wave,
                    max_total_tokens=token_remaining,max_usd=min(remaining,args.max_usd_per_wave),
                    approve_batch=True,count_tokens=True))
            poll(SimpleNamespace(out=target,poll_seconds=args.poll_seconds))
            if not (target/"summary.json").exists():
                write_json(root/"queue_status.json",{"status":"WAIT_PROVIDER_NOT_PASS","completed_waves":len(compiled),
                    "total_waves":len(plans),"estimated_completed_usd":spent,"tokens_completed":tokens})
                return 0
            t,u,s=summarize_usage(target)
        if s.get("plan_sha256")!=plan["plan_sha256"]:raise Block("completed wave plan digest mismatch")
        spent+=u;tokens+=t
        if spent>args.max_usd_total or tokens>args.max_total_tokens:
            raise Block("reported cumulative usage over cap; stop future waves")
        compiled.append({"path":target.name,"plan_sha256":s["plan_sha256"],
                         "summary_sha256":sha((target/"summary.json").read_bytes())})
        cm=completed_manifest(root,compiled,prior)
        # Fail closed on evidence before spending for later waves; prior conflicts remain flagged for reviewer.
        from compile_text_batch_waves import compile_waves
        compile_waves(cm,root/"combined")
        invalid=s.get("model_status_counts",{}).get("HOLD_INVALID_MODEL_RESPONSE",0)
        if invalid:
            write_json(root/"queue_status.json",{"status":"QUALITY_HOLD_INVALID_MODEL_RESPONSE_NO_NEXT_WAVE",
                "completed_waves":len(compiled),"total_waves":len(plans),"estimated_completed_usd":spent,
                "tokens_completed":tokens,"invalid_model_responses":invalid,
                "provider_finish_reason_counts":s.get("provider_finish_reason_counts",{}),
                "required_reviewed_summary_sha256":compiled[-1]["summary_sha256"],
                "release_certified":False})
            print("BLOCK: invalid model responses retained; completed spend accounted; no next wave.",file=sys.stderr,flush=True)
            return 2
        write_json(root/"queue_status.json",{"status":"COMPILED_WAVE_NOT_RELEASE","completed_waves":len(compiled),
                    "total_waves":len(plans),"estimated_completed_usd":spent,"tokens_completed":tokens})
    from compile_text_batch_waves import compile_waves
    compile_waves(root/"completed_waves.json",root/"combined")
    write_json(root/"queue_status.json",{"status":"ALL_WAVES_MODEL_SCREENED_NOT_RELEASE","completed_waves":len(plans),
                    "total_waves":len(plans),"estimated_completed_usd":spent,"tokens_completed":tokens})
    return 0

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--queue",type=Path,required=True);p.add_argument("--reference-dir",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True);p.add_argument("--max-usd-total",type=float,required=True)
    p.add_argument("--max-usd-per-wave",type=float,required=True);p.add_argument("--max-total-tokens",type=int,required=True)
    p.add_argument("--max-output-tokens",type=int,default=4096);p.add_argument("--max-requests-per-wave",type=int,default=12)
    p.add_argument("--thinking-level",choices=["LOW","MEDIUM"],default="MEDIUM")
    p.add_argument("--poll-seconds",type=int,default=600);p.add_argument("--approve-batch",action="store_true")
    p.add_argument("--approve-next-wave",metavar="PREVIOUS_SUMMARY_SHA256",help="explicitly unlock just one next wave")
    p.add_argument("--quality-receipt",type=Path,help="independently reviewed quality/cost receipt")
    p.add_argument("--quality-receipt-sha256",help="exact SHA256 pin of quality receipt")
    a=p.parse_args()
    try:
        if (any(x is not None for x in (a.approve_next_wave,a.quality_receipt,a.quality_receipt_sha256))
                and not all(x is not None for x in (a.approve_next_wave,a.quality_receipt,a.quality_receipt_sha256))):
            raise Block("all three next-wave approval flags must be supplied together")
        if not 0<=a.poll_seconds<=3600 or not math.isfinite(a.max_usd_per_wave) or a.max_usd_per_wave<=0:
            raise Block("invalid wave cap or polling time")
        return run(a)
    except (Block,ValueError,OSError,KeyError):
        print("BLOCK: wave execution stopped; inspect private checkpoint and reconcile, do not resubmit",file=sys.stderr)
        return 2
if __name__=="__main__":
    raise SystemExit(main())
