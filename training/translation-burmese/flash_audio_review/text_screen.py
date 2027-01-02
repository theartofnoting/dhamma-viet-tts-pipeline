"""Free text-only preflight for pinned EN/VI pairs. No RAW/audio/model access, no edits.
Pin CSV fields: talk, EN_sha256, VI_sha256, spans (integer for contiguous P001..Pnnn)
or span_ids (semicolon-separated, exact P/C/CNEW/CTAIL IDs). Output is a new private folder.
Any blocked talk still receives a summary row; the CLI exits 2 if any talk is blocked.
"""
import argparse,csv,hashlib,re,json
from collections import Counter
from pathlib import Path
from context_filter import parse_draft,classify,REVIEW,valid_span_id
from draft_rules import clean_talk,MY_RUN

UNC=re.compile(r"(?is)\\?\[\s*UNCERTAIN\b[^\]]*\]")
REC=re.compile(r"(?mi)^.*ORIGINAL RECITATION[^\r\n]*$")

def read_scope(pin):
    if pin.get("span_ids"):
        ids=pin["span_ids"].split(";")
        if pin.get("spans") and int(pin["spans"])!=len(ids):
            raise ValueError("inconsistent span count")
    else:
        n=int(pin["spans"])
        if not 1<=n<=999:
            raise ValueError("invalid span count")
        ids=[f"P{i:03d}" for i in range(1,n+1)]
    if not ids or len(set(ids))!=len(ids) or any(not valid_span_id(sid) for sid in ids):
        raise ValueError("bad scope")
    return ids

def read_pair(drafts,pin):
    talk=pin["talk"]
    if not re.fullmatch(r"\d\.\d{3}",talk): raise ValueError("invalid talk")
    ids=read_scope(pin)
    parts={}
    for lang,suffix in [("EN","eng"),("VI","viet")]:
        data=(drafts/f"{talk}_Dhamma_Talk_{suffix}.txt").read_bytes()
        if hashlib.sha256(data).hexdigest()!=pin[f"{lang}_sha256"]: raise ValueError("source SHA mismatch")
        parsed=parse_draft(data,lang)
        if list(parsed)!=ids: raise ValueError("scope or order mismatch")
        for sid,body in parsed.items():parts.setdefault(sid,{})[lang]=body
    return parts

def screen(parts):
    _,fixes,asks=clean_talk(parts)
    counts=Counter();warnings=[]
    for sid,langs in parts.items():
        for lang,body in langs.items():
            u=[m.span() for m in UNC.finditer(body)];r=[m.span() for m in REC.finditer(body)]
            for m in MY_RUN.finditer(body):
                a,b=m.span()
                if any(x<=a<b<=y for x,y in u): status="KEEP_EXPLICIT_UNCERTAIN"
                elif any(x<=a<b<=y for x,y in r): status="KEEP_RECITATION_LINE"
                else: status=classify(body,a,b)
                counts[status]+=1
                if status==REVIEW:
                    warnings.append(dict(span=sid,lang=lang,rule="BURMESE_OUTSIDE_EXPLICIT_MARKER",offset_start_in_span=a,offset_end_in_span=b,before=m[0],action="REVIEW_NOT_DELETE"))
    for x in fixes+asks:
        if x["rule"]=="BURMESE_LEFT":continue
        counts[x["rule"]]+=1
        warnings.append(dict(span=x["span"],lang=x["lang"],rule=x["rule"],offset_start_in_span="",offset_end_in_span="",before=x.get("before",x.get("text","")),action="REVIEW_NOT_APPLIED"))
    return counts,warnings

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pins",type=Path,required=True);p.add_argument("--drafts",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    if a.out.exists():raise SystemExit("BLOCK: output exists")
    with a.pins.open(encoding="utf-8-sig",newline="") as f:
        pins=list(csv.DictReader(f))
    if not pins or len({pin["talk"] for pin in pins})!=len(pins):raise SystemExit("BLOCK: missing or duplicate talk")
    summaries=[];issues=[]
    for pin in pins:
        expected=[]
        try:
            expected=read_scope(pin)
            parts=read_pair(a.drafts,pin)
            counts,warnings=screen(parts)
            summaries.append(dict(talk=pin["talk"],spans=len(parts),status="TEXT_SCREEN_ONLY",counts=json.dumps(counts,ensure_ascii=False),warnings=len(warnings),audio="HOLD",applied=0,expected_span_ids=";".join(expected),screened_span_ids=";".join(parts),block_reason=""))
            issues.extend(dict(x,talk=pin["talk"],EN_sha256=pin["EN_sha256"],VI_sha256=pin["VI_sha256"]) for x in warnings)
        except (ValueError,OSError,KeyError,TypeError) as exc:
            reason=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
            summaries.append(dict(talk=pin["talk"],spans=0,status="BLOCK_SOURCE_OR_STRUCTURE",counts="{}",warnings="",audio="HOLD",applied=0,expected_span_ids=";".join(expected),screened_span_ids="",block_reason=reason))
    a.out.mkdir(mode=0o700,parents=True)
    for name,rows,fields in (
        ("summary.csv",summaries,["talk","spans","status","counts","warnings","audio","applied","expected_span_ids","screened_span_ids","block_reason"]),
        ("review_queue.csv",issues,["talk","span","lang","rule","offset_start_in_span","offset_end_in_span","before","action","EN_sha256","VI_sha256"]),
    ):
        with (a.out/name).open("x",encoding="utf-8-sig",newline="") as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    blocked=sum(r["status"].startswith("BLOCK") for r in summaries)
    print("Talks:",len(summaries),"screened:",len(summaries)-blocked,"blocked:",blocked,"warnings (screened only):",len(issues))
    return 2 if blocked else 0

if __name__=="__main__":raise SystemExit(main())
