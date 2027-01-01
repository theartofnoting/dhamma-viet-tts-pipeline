#!/usr/bin/env python3
"""Offline AON workflow checks. Never calls models, changes sources or publishes."""
import argparse, csv, hashlib, json, re, sys
from collections import Counter
from pathlib import Path

NAME = re.compile(r"(?P<talk>\d\.\d{3})_Dhamma_Talk_(?P<lang>eng|viet)\.txt$")
TID = re.compile(r"\d\.\d{3}$")
SHA = re.compile(r"[0-9a-f]{64}$")
CHECKS = ("mapping","audio_full","burmese_spelling","en_fidelity","vi_fidelity","omission_addition","polarity_numbers","pali","speaker_privacy","recitation","timestamps","rights","dictionary")
ARTIFACTS = ("audio","raw","en","vi","timeline")
def digest(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for c in iter(lambda:f.read(1024*1024),b""):h.update(c)
    return h.hexdigest()
def parse(text,lang):
    # Recognize both native unbracketed and bracketed P anchors, plus escaped legacy.
    # Accept only full matching begin/end sequences, never assume from a suffix.
    mark=re.compile(r"^(?P<open>\[)?P(?P<id>\d{3}) (?P<kind>EN|VI|END)(?P<close>\])?[ \t]*$")
    lines=text.splitlines(keepends=True)
    out={};active=None;body=[]
    for line in lines:
        m=mark.fullmatch(line.rstrip("\r\n"))
        if not m:
            if active is not None:body.append(line)
            continue
        if bool(m['open'])!=bool(m['close']):raise ValueError("unbalanced P marker")
        tid=m['id'];kind=m['kind'];style=bool(m['open'])
        if kind==lang:
            if active is not None or tid in out:raise ValueError("duplicate or nested P span")
            active=(tid,style);body=[]
        elif kind=="END":
            if active!=(tid,style) or not "".join(body).strip():raise ValueError("missing, mismatched or empty P span")
            out[tid]="".join(body).strip();active=None;body=[]
        else:raise ValueError("wrong-language P marker")
    if active is not None:raise ValueError("missing P END")
    if not out:
        legacy=list(re.finditer(r"^\\\[P(\d{3})\\\][ \t]*$",text,re.M))
        if legacy:
            out={m[1]:text[m.end():(legacy[i+1].start() if i+1<len(legacy) else len(text))].strip() for i,m in enumerate(legacy)}
            if len(out)!=len(legacy):raise ValueError("duplicate legacy P marker")
    if not out or list(out)!=[f"{i:03d}" for i in range(1,len(out)+1)] or not all(out.values()):
        raise ValueError("missing/duplicated/noncontiguous/empty P spans")
    return out
def markers(s):
    return {"uncertain":len(re.findall(r"(?:\bUNCERTAIN[ \t]*:|\[UNCERTAIN(?:\\)?\])",s)), "recitation":len(re.findall(r"\[ORIGINAL RECITATION(?:[^\]\n]*?)\\?\]",s,re.I))}
def audit(folder):
    pairs={}; findings=[]
    for p in sorted(Path(folder).glob("*.txt")):
        m=NAME.fullmatch(p.name)
        if m:pairs.setdefault(m["talk"],{})[m["lang"]]=p
    rows=[]
    for tid,files in sorted(pairs.items()):
        errors=[]; warnings=[]; counts={}; pins={}
        if set(files)!={"eng","viet"}:errors.append("missing_language")
        else:
            try:
                en,vi=(parse(files[k].read_text(encoding="utf-8-sig"),lang) for k,lang in (("eng","EN"),("viet","VI")))
                pins={k:digest(p) for k,p in files.items()}
                counts={"en_spans":len(en),"vi_spans":len(vi)}
                if list(en)!=list(vi):errors.append("span_id_mismatch")
                for n in set(en)&set(vi):
                    a,b=markers(en[n]),markers(vi[n])
                    if a!=b:warnings.append({"span":n,"markers_en":a,"markers_vi":b})
                counts.update({"en_"+k:v for k,v in markers("\n".join(en.values())).items()})
                counts.update({"vi_"+k:v for k,v in markers("\n".join(vi.values())).items()})
            except (ValueError,UnicodeError) as e:errors.append(str(e))
        rows.append({"talk_id":tid,"status":"STRUCTURAL_HOLD" if errors or warnings else "STRUCTURE_OK_ONLY","errors":errors,"review_flags":warnings,"counts":counts,"sha256":pins,"release":"HOLD"})
    if not rows:findings.append("no matching drafts")
    return {"pairs":len(rows),"structural_ok":sum(r["status"]=="STRUCTURE_OK_ONLY" for r in rows),"structural_hold":sum(r["status"]!="STRUCTURE_OK_ONLY" for r in rows),"release_certified":0,"findings":findings,"rows":rows}
def check_ledger(path):
    # Export TALK_REVIEW as plain CSV; preserve written status and do not infer audio PASS.
    with open(path,encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
    seen=set(); problems=[]; out=[]
    for i,r in enumerate(rows,2):
        t=r.get("Mã bài","").strip()
        if not TID.fullmatch(t) or t in seen:problems.append(f"row {i}: invalid/duplicate talk id");continue
        seen.add(t)
        try:
            done=int(r["Đoạn đã rà văn bản"]);raw_total=r["Tổng đoạn (kế hoạch)"].strip()
            total=None if raw_total in ("Chưa rõ","UNKNOWN","") else int(raw_total)
            if done<0 or (total is not None and done>total) or (total is None and done!=0):raise ValueError()
            if not r.get("Bản dịch Anh–Việt","").strip():raise ValueError()
        except (KeyError,ValueError,TypeError):problems.append(f"row {i}: invalid counts");continue
        out.append({"talk_id":t,"text_reviewed":done,"planned_spans":total,"draft_status":r.get("Bản dịch Anh–Việt",""),"github_status":r.get("GitHub",""),"audio_recorded":r.get("Rà audio / bản gốc",""),"next_action":r.get("Trạng thái tiếp theo",""),"release":"NOT_CERTIFIED_BY_LEDGER"})
    return {"source_rows":len(rows),"unique_talks":len(seen),"text_reviewed_spans":sum(r["text_reviewed"] for r in out),"unknown_planned":sum(r["planned_spans"] is None for r in out),"errors":problems,"rows":out}
def verify_release(manifest,receipt,root):
    """Require review attestations bound to exact bytes. Does not judge human evidence truth."""
    errors=[];tid=manifest.get("talk_id")
    if not isinstance(tid,str) or not TID.fullmatch(tid):errors.append("invalid talk")
    if receipt.get("talk_id")!=tid:errors.append("receipt talk mismatch")
    pins={}
    for a in ARTIFACTS:
        item=manifest.get("artifacts",{}).get(a,{})
        try:
            p=(root/item["path"]).resolve()
            if not p.is_relative_to(root.resolve()) or not p.is_file():raise ValueError()
            pin=digest(p)
            if pin!=item.get("sha256") or not SHA.fullmatch(pin):raise ValueError()
            pins[a]=pin
        except (KeyError,TypeError,ValueError,OSError):errors.append("missing/drift/bad artifact: "+a)
    if receipt.get("source_sha256")!=pins:errors.append("receipt not bound to exact artifacts")
    if manifest.get("folder_transfer") is True:
        if manifest.get("adr026_start_middle_end")!=["MATCH","MATCH","MATCH"]:errors.append("ADR-026 not established")
    if manifest.get("folder_transfer") not in (True,False):errors.append("folder_transfer unresolved")
    # Owner/reviewer authorization happens outside this program; no model can promote itself.
    owner=receipt.get("owner_approval",{})
    author=receipt.get("author")
    reviewer=receipt.get("reviewer")
    if not all(isinstance(x,str) and x.strip() for x in (author,reviewer)) or author==reviewer:errors.append("independent reviewer required")
    if receipt.get("reviewer_kind")!="HUMAN" or owner.get("decision")!="APPROVED" or not owner.get("reference") or not owner.get("approved_by"):errors.append("human review and owner approval required")
    checks=receipt.get("checks",{})
    for c in CHECKS:
        record=checks.get(c,{})
        if record.get("status")!="PASS" or not isinstance(record.get("evidence"),str) or not record["evidence"].strip():errors.append("unresolved: "+c)
    if receipt.get("issues_open")!=0:errors.append("open issues")
    return {"talk_id":tid,"status":"HOLD" if errors else "ELIGIBLE_FOR_MANUAL_RELEASE","errors":errors,
            "meaning":"attestation completeness and byte integrity only; never auto-publishes"}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--out",required=True,type=Path)
    sub=p.add_subparsers(dest="op",required=True)
    a=sub.add_parser("audit-drafts");a.add_argument("folder",type=Path)
    a=sub.add_parser("check-ledger");a.add_argument("csv",type=Path)
    a=sub.add_parser("gate");a.add_argument("manifest",type=Path);a.add_argument("receipt",type=Path)
    args=p.parse_args()
    if args.op=="audit-drafts":r=audit(args.folder);bad=bool(r["structural_hold"] or r["findings"])
    elif args.op=="check-ledger":r=check_ledger(args.csv);bad=bool(r["errors"])
    else:r=verify_release(json.loads(args.manifest.read_text()),json.loads(args.receipt.read_text()),args.manifest.resolve().parent);bad=r["status"]=="HOLD"
    args.out.parent.mkdir(parents=True,exist_ok=True);tmp=args.out.with_suffix(args.out.suffix+".tmp");tmp.write_text(json.dumps(r,ensure_ascii=False,indent=2)+"\n",encoding="utf8");tmp.replace(args.out)
    print(json.dumps({k:v for k,v in r.items() if k not in ("rows",)},ensure_ascii=False));return 2 if bad else 0
if __name__=="__main__":sys.exit(main())
