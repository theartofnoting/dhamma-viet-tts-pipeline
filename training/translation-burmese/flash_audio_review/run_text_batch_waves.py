#!/usr/bin/env python3
"""Private, restartable sequential Batch QA waves with a cumulative budget.
Never calls Standard/Flex, never re-submits an ambiguous operation, never
turns a model screen into release approval. Data/receipts remain private.
"""
import argparse
import math
import sys
from pathlib import Path
from types import SimpleNamespace
from aon_batch_text_review import (Block, audit_out, build_plan, save_plan,
                                   sha, read_json, write_json, submit, poll)

def wave_specs(manifest):
    p=Path(manifest).resolve()
    root=p.parent
    data=read_json(p)
    if not isinstance(data,dict) or set(data)!={"waves"} or not isinstance(data["waves"],list) or not data["waves"]:
        raise Block("invalid private wave queue")
    seen=set();specs=[]
    for spec in data["waves"]:
        if not isinstance(spec,dict) or set(spec)!={"manifest","sha256"}:
            raise Block("invalid wave entry")
        x=Path(spec["manifest"])
        if x.is_absolute() or ".." in x.parts:
            raise Block("manifest must stay in private queue folder")
        f=(root/x).resolve()
        if not f.is_relative_to(root) or f in seen or sha(f.read_bytes())!=spec["sha256"]:
            raise Block("wave manifest pin or duplicate failed")
        seen.add(f);specs.append(f)
    return specs

def summarize_usage(out):
    info=read_json(out/"summary.json")
    if info.get("status")!="MODEL_SCREEN_COMPLETE_NOT_RELEASE" or info.get("audio_status")!="NOT_CERTIFIED":
        raise Block("wave result is not a completed model screen")
    if info.get("usage_known")!=info.get("requests") or info.get("estimated_batch_usd") is None:
        raise Block("unknown usage; no next wave")
    if info.get("model_status_counts",{}).get("HOLD_INVALID_MODEL_RESPONSE",0):
        raise Block("invalid model result; review before next wave")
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
    specs=wave_specs(args.queue)
    plans=[];all_keys=set()
    for i,p in enumerate(specs,1):
        plan,batch,_=build_plan(p,args.reference_dir,args.max_output_tokens)
        if set(plan["inputs"])&all_keys:raise Block("duplicate talk/span across planned waves")
        all_keys.update(plan["inputs"])
        if plan["requests"]>args.max_requests_per_wave:raise Block("wave request cap exceeded")
        target=root/f"wave_{i:03d}"
        save_plan(target,plan,batch);plans.append((p,plan,target))
    spent=0.;tokens=0;compiled=[]
    for p,plan,target in plans:
        if (target/"summary.json").exists():
            t,u,s=summarize_usage(target)
        else:
            resume=(target/"state.json").exists() or (target/"submit.lock").exists()
            if not resume:
                remaining=args.max_usd_total-spent;token_remaining=args.max_total_tokens-tokens
                if remaining<=0 or token_remaining<=0:raise Block("cumulative budget exhausted")
                submit(SimpleNamespace(manifest=p,reference_dir=args.reference_dir,out=target,
                    max_output_tokens=args.max_output_tokens,max_requests=args.max_requests_per_wave,
                    max_total_tokens=token_remaining,max_usd=min(remaining,args.max_usd_per_wave),
                    approve_batch=True,count_tokens=True))
            poll(SimpleNamespace(out=target,poll_seconds=args.poll_seconds))
            if not (target/"summary.json").exists():
                write_json(root/"queue_status.json",{"status":"WAIT_PROVIDER_NOT_PASS","completed_waves":len(compiled),
                    "total_waves":len(plans),"estimated_completed_usd":spent,"tokens_completed":tokens})
                return 0
            t,u,s=summarize_usage(target)
        spent+=u;tokens+=t
        if spent>args.max_usd_total or tokens>args.max_total_tokens:
            raise Block("reported cumulative usage over cap; stop future waves")
        compiled.append({"path":target.name,"plan_sha256":s["plan_sha256"],
                         "summary_sha256":sha((target/"summary.json").read_bytes())})
        write_json(root/"completed_waves.json",{"waves":compiled})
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
    p.add_argument("--max-output-tokens",type=int,default=2048);p.add_argument("--max-requests-per-wave",type=int,default=12)
    p.add_argument("--poll-seconds",type=int,default=600);p.add_argument("--approve-batch",action="store_true")
    a=p.parse_args()
    try:
        if not 0<=a.poll_seconds<=3600 or not math.isfinite(a.max_usd_per_wave) or a.max_usd_per_wave<=0:
            raise Block("invalid wave cap or polling time")
        return run(a)
    except (Block,ValueError,OSError,KeyError):
        print("BLOCK: wave execution stopped; inspect private checkpoint and reconcile, do not resubmit",file=sys.stderr)
        return 2
if __name__=="__main__":
    raise SystemExit(main())
