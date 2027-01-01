#!/usr/bin/env python3
"""Offline private combination of completed Batch text waves; no auto-acceptance."""
import argparse
import csv
import decimal
import json
from pathlib import Path
import re
import sys
from aon_batch_text_review import Block, sha, read_json, write_json, private_csv, audit_out

PIN = re.compile(r"[0-9a-f]{64}")
TALK = re.compile(r"[0-9]\.[0-9]{3}")
SPAN = re.compile(r"P[0-9]{3}")
PROGRESS_FIELDS=["talk_id","span_id","review_mode","text_status","issues","audio_status","request_sha256","receipt_sha256","receipt","independent_review","estimated_batch_usd"]
FINDING_FIELDS=["talk_id","span_id","type","severity","source_lang","source_anchor","target_lang","target_anchor","before","suggested_after","reason","decision","receipt","independent_review"]
PRIOR_FIELDS=["talk_id","span_id","target_lang","before","after"]

def confined(root, value):
    if not isinstance(value,str):raise Block("invalid path")
    rel=Path(value)
    if rel.is_absolute() or ".." in rel.parts:raise Block("path must be relative and confined")
    p=(root/rel).resolve()
    if not p.is_relative_to(root):raise Block("path escapes manifest folder")
    return p

def pinned(path,digest):
    if not isinstance(digest,str) or not PIN.fullmatch(digest) or sha(path.read_bytes())!=digest:
        raise Block("pinned artifact hash mismatch")
    return path

def csv_read(path,fields):
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        r=csv.DictReader(f)
        if not set(fields)<=set(r.fieldnames or []):raise Block("CSV columns missing")
        return list(r)

def count(value):
    try:
        if isinstance(value,bool):raise ValueError
        n=int(value)
        if str(n)!=str(value) or n<0:raise ValueError
        return n
    except (ValueError,TypeError):raise Block("invalid non-negative count") from None

def money(v):
    if isinstance(v,bool) or v is None or v=="":return None
    try:
        d=decimal.Decimal(str(v))
        return d if d.is_finite() and d>=0 else None
    except decimal.InvalidOperation:return None

def key(r):
    t,p=r.get("talk_id"),r.get("span_id")
    if not isinstance(t,str) or not TALK.fullmatch(t) or not isinstance(p,str) or not SPAN.fullmatch(p):
        raise Block("invalid talk/span")
    return t,p

def compile_waves(manifest,out):
    root=Path(manifest).resolve().parent
    manifest_obj=read_json(manifest)
    if not isinstance(manifest_obj,dict) or not isinstance(manifest_obj.get("waves"),list) or not manifest_obj["waves"]:
        raise Block("wave manifest missing")
    prior={}
    prior_supplied="prior_accepted" in manifest_obj
    prior_input_sha256=None
    prior_input_rows=None
    if prior_supplied:
        spec=manifest_obj["prior_accepted"]
        if not isinstance(spec,dict) or set(spec)!={"path","sha256"}:
            raise Block("prior accepted input must carry path and SHA256 pin")
        path=pinned(confined(root,spec["path"]),spec["sha256"])
        prior_input_sha256=spec["sha256"]
        rows=csv_read(path,PRIOR_FIELDS)
        prior_input_rows=len(rows)
        for row in rows:
            k=(*key(row),row["target_lang"],row["before"])
            if row["target_lang"] not in ("EN","VI") or not row["before"] or not row["after"]:
                raise Block("invalid prior accepted delta")
            if k in prior and prior[k]!=row["after"]:raise Block("conflicting prior accepted deltas")
            prior[k]=row["after"]
    combined=[];queue=[];statuses={};seen=set();digests=set();superseded=[];responses=0;markers=[];usage_count=0;cost=decimal.Decimal(0);tokens=[0,0,0]
    for spec in manifest_obj["waves"]:
        path=confined(root,spec["path"])
        js=pinned(path/"summary.json",spec["summary_sha256"])
        summary=read_json(js)
        d=summary.get("plan_sha256")
        if d!=spec.get("plan_sha256") or not isinstance(d,str) or not PIN.fullmatch(d) or d in digests:
            raise Block("wrong/duplicate wave plan digest")
        # A retry wave names the earlier plan whose unusable replies it replaces.
        repairs=spec.get("repairs_plan_sha256")
        if repairs is not None and repairs not in digests:raise Block("retry wave must follow the wave it repairs")
        digests.add(d)
        if summary.get("status")!="MODEL_SCREEN_COMPLETE_NOT_RELEASE" or summary.get("audio_status")!="NOT_CERTIFIED":
            raise Block("wave not compiled or unsafe status")
        pins=summary.get("compiled_sha256",{})
        progress=csv_read(pinned(path/"review_progress.csv",pins.get("review_progress.csv")),PROGRESS_FIELDS)
        findings=csv_read(pinned(path/"candidate_findings.csv",pins.get("candidate_findings.csv")),FINDING_FIELDS)
        if len(progress)!=count(summary.get("requests")) or len(findings)!=count(summary.get("issues")):
            raise Block("wave coverage/count mismatch")
        progress_map={};issue_count={};wave_cost=decimal.Decimal(0);wave_usage=0
        for row in progress:
            k=key(row)
            if k in progress_map:raise Block("duplicate talk+span inside one wave")
            old=None
            if repairs is not None:
                old=next((x for x in combined if key(x)==k and x["wave_plan_sha256"]==repairs),None)
                if old is None or old["text_status"]!="HOLD_INVALID_MODEL_RESPONSE":
                    raise Block("retry may only replace an invalid response of the wave it repairs")
            elif k in seen:raise Block("duplicate talk+span across waves")
            seen.add(k);progress_map[k]=row
            if row["audio_status"]!="NOT_CERTIFIED" or row["independent_review"]!="REQUIRED":raise Block("unsafe progress certification")
            status=row["text_status"]
            if status not in ("PASS_TEXT_ONLY","RETURN_FOR_FIX","HOLD_TEXT","HOLD_INVALID_MODEL_RESPONSE"):raise Block("invalid text state")
            recpath=pinned(confined(path,row["receipt"]),row["receipt_sha256"])
            receipt=read_json(recpath)
            if key(receipt)!=k or receipt.get("plan_sha256")!=d or receipt.get("status")!=status or receipt.get("audio_status")!="NOT_CERTIFIED":
                raise Block("receipt identity/status mismatch")
            if receipt.get("input_pins",{}).get("request_sha256")!=row["request_sha256"]:raise Block("request pin mismatch")
            if old is not None:
                before=read_json(pinned(confined(root,old["wave_receipt"]),old["receipt_sha256"]))
                source=receipt["input_pins"].get("source_sha256")
                if not source or source!=before.get("input_pins",{}).get("source_sha256"):
                    raise Block("retry source text differs from the response it replaces")
                # The old row leaves the result, but its tokens and cost stay in the totals.
                combined.remove(old);statuses[old["text_status"]]-=1
                superseded.append({"talk_id":k[0],"span_id":k[1],"plan_sha256":repairs,"receipt_sha256":old["receipt_sha256"],
                                   "replaced_by_plan_sha256":d})
            recissues=receipt.get("result",{}).get("issues",[])
            if not isinstance(recissues,list) or len(recissues)!=count(row["issues"]):raise Block("receipt issue count mismatch")
            issue_count[k]=list(recissues)
            u=receipt.get("usage",{})
            n=[u.get("prompt_tokens"),u.get("output_tokens"),u.get("thinking_tokens")]
            amt=money(u.get("estimated_batch_usd"))
            if all(isinstance(x,int) and not isinstance(x,bool) and x>=0 for x in n) and amt is not None:
                csv_amt=money(row["estimated_batch_usd"])
                if csv_amt!=amt:raise Block("usage cost CSV/receipt mismatch")
                wave_usage+=1;wave_cost+=amt;tokens=[a+b for a,b in zip(tokens,n)]
            elif row["estimated_batch_usd"]!="":
                raise Block("cost without verified usage metadata")
            statuses[status]=statuses.get(status,0)+1;responses+=1
            combined.append(dict(row,wave_plan_sha256=d,wave_receipt=str(Path(spec["path"])/row["receipt"])))
        for row in findings:
            k=key(row)
            if k not in progress_map or row["receipt"]!=progress_map[k]["receipt"] or row["decision"]!=progress_map[k]["text_status"]:
                raise Block("finding not mapped to exact span receipt")
            ground={f:row[f] for f in FINDING_FIELDS[2:11]}
            if ground not in issue_count[k]:raise Block("finding differs from compiled receipt")
            issue_count[k].remove(ground)
            prior_key=(*k,row["target_lang"],row["before"])
            prev=prior.get(prior_key)
            compare="COMPARED_NO_MATCH" if prior_supplied else "NOT_COMPARED_NO_PRIOR_INPUT"
            if prev is not None:
                compare="MATCH_PRIOR_ACCEPTED_DELTA_REVERIFY_VERSION" if prev==row["suggested_after"] else "CONFLICT_PRIOR_ACCEPTED_DELTA"
            queue.append(dict(row,wave_plan_sha256=d,wave_receipt=str(Path(spec["path"])/row["receipt"]),prior_comparison=compare))
        if any(issue_count.values()):raise Block("finding missing from compiled queue")
        if wave_usage!=count(summary.get("usage_known")):raise Block("usage coverage mismatch")
        # Decimal sum of provider float estimates may differ by tiny display precision.
        if wave_usage==len(progress):
            declared=money(summary.get("estimated_batch_usd"))
            if declared is None or abs(wave_cost-declared)>decimal.Decimal("0.000000001"):raise Block("wave estimate mismatch")
        elif summary.get("estimated_batch_usd") is not None:raise Block("wave reports total cost with incomplete usage")
        usage_count+=wave_usage;cost+=wave_cost
        markers.append({"wave_plan_sha256":d,"summary_sha256":spec["summary_sha256"],"requests":len(progress)})
    out=audit_out(out);out.mkdir(parents=True,exist_ok=True)
    combined.sort(key=lambda x:(x["talk_id"],x["span_id"]))
    queue.sort(key=lambda x:(x["talk_id"],x["span_id"],x["type"],x["target_lang"]))
    private_csv(out/"combined_review_progress.csv",PROGRESS_FIELDS+["wave_plan_sha256","wave_receipt"],combined)
    private_csv(out/"combined_candidate_findings.csv",FINDING_FIELDS+["wave_plan_sha256","wave_receipt","prior_comparison"],queue)
    known=usage_count==responses
    statuses={k:v for k,v in statuses.items() if v}
    summary={"status":"COMBINED_MODEL_SCREEN_NOT_RELEASE","audio_status":"NOT_CERTIFIED","waves":markers,
             "talks":len({r["talk_id"] for r in combined}),"spans":len(combined),"responses":responses,"superseded_invalid_responses":superseded,"issues":len(queue),"model_status_counts":statuses,
             "usage_known":usage_count,"usage_unknown":responses-usage_count,
             "estimated_batch_usd":str(cost) if known else None,"known_cost_subtotal_usd":str(cost),
             "prompt_tokens":tokens[0] if known else None,"output_tokens":tokens[1] if known else None,
             "thinking_tokens":tokens[2] if known else None,"billing_dashboard_verified":False,
             "prior_comparison_status":"COMPARED_PINNED_PRIOR_INPUT" if prior_supplied else "NOT_COMPARED_NO_PRIOR_INPUT",
             "prior_input_sha256":prior_input_sha256,"prior_input_rows":prior_input_rows,
             "prior_unique_delta_keys":len(prior) if prior_supplied else None,
             "prior_compared_findings":len(queue) if prior_supplied else 0,
             "prior_no_match":sum(r["prior_comparison"]=="COMPARED_NO_MATCH" for r in queue) if prior_supplied else None,
             "prior_exact_matches":sum(r["prior_comparison"]=="MATCH_PRIOR_ACCEPTED_DELTA_REVERIFY_VERSION" for r in queue) if prior_supplied else None,
             "prior_conflicts":sum(r["prior_comparison"]=="CONFLICT_PRIOR_ACCEPTED_DELTA" for r in queue) if prior_supplied else None,
             "prior_not_compared":0 if prior_supplied else len(queue),
             "independent_review_required":True,
             "compiled_sha256":{n:sha((out/n).read_bytes()) for n in ("combined_review_progress.csv","combined_candidate_findings.csv")}}
    write_json(out/"combined_summary.json",summary)
    return summary

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--manifest",type=Path,required=True);p.add_argument("--out",type=Path,required=True);a=p.parse_args()
    try:
        print(json.dumps(compile_waves(a.manifest,a.out),ensure_ascii=False))
        return 0
    except (Block,FileNotFoundError,PermissionError,KeyError,ValueError):
        print("BLOCK: private wave manifest, evidence pins or wave coverage did not verify", file=sys.stderr)
        return 2
if __name__=="__main__":raise SystemExit(main())
