#!/usr/bin/env python3
"""Offline AON workflow checks. Never calls models, changes sources or publishes."""
import argparse, csv, hashlib, json, re, sys
from collections import Counter
from itertools import combinations
from pathlib import Path

NAME = re.compile(r"(?P<talk>\d\.\d{3})_Dhamma_Talk_(?P<lang>eng|viet)\.txt$")
TID = re.compile(r"\d\.\d{3}$")
SHA = re.compile(r"[0-9a-f]{64}$")
CHECKS = ("mapping","audio_full","burmese_spelling","en_fidelity","vi_fidelity","omission_addition","polarity_numbers","pali","speaker_privacy","recitation","timestamps","rights","dictionary")
ARTIFACTS = ("audio","raw","en","vi","timeline")
RELEASE_KIND = "aon_release_manifest"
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
def file_bytes(root,path):
    """Resolve a manifest-relative file that cannot leave the manifest folder."""
    if not isinstance(path,str) or not path.strip():raise ValueError("no path")
    rel=Path(path)
    if rel.is_absolute() or ".." in rel.parts:raise ValueError("path must be relative, without '..'")
    base=Path(root).resolve()
    try:p=(base/rel).resolve()
    except RuntimeError:raise ValueError("symlink loop")  # Python < 3.13
    if not p.is_relative_to(base):raise ValueError("path leaves the manifest folder")
    if not p.is_file():raise ValueError("file not found")
    return p
def text(x):return isinstance(x,str) and bool(x.strip())
def check_evidence(ref,item,tid,pins,root):
    """Return why this {path, sha256} reference does not prove `item`, or None."""
    if not isinstance(ref,dict):return "evidence must be an object with path and sha256"
    pin=ref.get("sha256")
    if not isinstance(pin,str) or not SHA.fullmatch(pin):return "evidence sha256 missing or malformed"
    try:
        data=file_bytes(root,ref.get("path")).read_bytes()
        if not data:return "evidence file is empty"
        if hashlib.sha256(data).hexdigest()!=pin:return "evidence sha256 does not match the file"
        doc=json.loads(data.decode("utf-8"))
    except (json.JSONDecodeError,UnicodeError,RecursionError):return "evidence is not valid JSON"
    except (OSError,ValueError) as e:return "evidence file rejected: "+str(getattr(e,"strerror",None) or e)
    if not isinstance(doc,dict):return "evidence JSON must be an object"
    if doc.get("talk_id")!=tid:return "evidence is for another talk"
    covers=doc.get("covers")
    if not isinstance(covers,list) or item not in covers:return "evidence does not cover this item"
    if not pins or doc.get("source_sha256")!=pins:return "evidence not bound to the current source files"
    return None
def verify_release(manifest,receipt,root):
    """Require review attestations bound to exact bytes. Does not judge human evidence truth."""
    errors=[]
    if not isinstance(manifest,dict):manifest={};errors.append("manifest must be a JSON object")
    if not isinstance(receipt,dict):receipt={};errors.append("receipt must be a JSON object")
    tid=manifest.get("talk_id")
    if not isinstance(tid,str) or not TID.fullmatch(tid):errors.append("invalid talk");tid=None
    if receipt.get("talk_id")!=tid:errors.append("receipt talk mismatch")
    artifacts=manifest.get("artifacts")
    if not isinstance(artifacts,dict):artifacts={}
    pins={}
    for a in ARTIFACTS:
        item=artifacts.get(a)
        try:
            if not isinstance(item,dict):raise ValueError()
            pin=digest(file_bytes(root,item.get("path")))
            if pin!=item.get("sha256"):raise ValueError()
            pins[a]=pin
        except (ValueError,OSError):errors.append("missing/drift/bad artifact: "+a)
    # One file must not stand in for two roles, whether by the same path or by a copy.
    for first,second in combinations(pins,2):
        if pins[first]==pins[second]:errors.append(f"identical artifacts: {first} and {second}")
    if receipt.get("source_sha256")!=pins:errors.append("receipt not bound to exact artifacts")
    # Evidence must name all five source files; a partial set proves nothing.
    full=pins if len(pins)==len(ARTIFACTS) else None
    transfer=manifest.get("folder_transfer")
    if not isinstance(transfer,bool):errors.append("folder_transfer unresolved")
    elif transfer and manifest.get("adr026_start_middle_end")!=["MATCH","MATCH","MATCH"]:errors.append("ADR-026 not established")
    # Owner/reviewer authorization happens outside this program; no model can promote itself.
    owner=receipt.get("owner_approval")
    if not isinstance(owner,dict):owner={}
    author=receipt.get("author");reviewer=receipt.get("reviewer")
    if not (text(author) and text(reviewer)) or author.strip().casefold()==reviewer.strip().casefold():errors.append("independent reviewer required")
    if receipt.get("reviewer_kind")!="HUMAN" or owner.get("decision")!="APPROVED" or not text(owner.get("approved_by")):errors.append("human review and owner approval required")
    why=check_evidence(owner.get("reference"),"owner_approval",tid,full,root)
    if why:errors.append("owner_approval: "+why)
    checks=receipt.get("checks")
    if not isinstance(checks,dict):checks={}
    for c in CHECKS:
        record=checks.get(c)
        if not isinstance(record,dict) or record.get("status")!="PASS":errors.append("unresolved: "+c);continue
        why=check_evidence(record.get("evidence"),c,tid,full,root)
        if why:errors.append(f"unresolved: {c}: {why}")
    open_issues=receipt.get("issues_open")
    if type(open_issues) is not int or open_issues!=0:errors.append("open issues")
    return {"talk_id":tid,"status":"HOLD" if errors else "ELIGIBLE_FOR_MANUAL_RELEASE","errors":errors,
            "meaning":"attestation completeness and byte integrity only; never auto-publishes"}
def read_json(path,label,errors):
    """Return (document, bytes); a file that cannot be read becomes a HOLD reason."""
    try:
        data=Path(path).read_bytes()
        return json.loads(data.decode("utf-8")),data
    except (OSError,ValueError,RecursionError):
        errors.append(label+" is missing or not valid JSON");return None,b""
def release_manifest(manifest,receipt_bytes):
    """Only talk id, file names and hashes: no people, links or folders. Call only when ELIGIBLE."""
    files={}
    for a in ARTIFACTS:
        item=manifest["artifacts"][a];name=Path(item["path"]).name
        if "@" in name or not name.isprintable():raise ValueError("file name not safe for a release manifest: "+a)
        files[a]={"name":name,"sha256":item["sha256"]}
    return {"kind":RELEASE_KIND,"schema_version":1,"talk_id":manifest["talk_id"],"files":files,
            "receipt_sha256":hashlib.sha256(receipt_bytes).hexdigest()}
def remove_old_release(path,protected):
    """Delete an earlier release manifest so a HOLD never leaves one looking valid."""
    if path.resolve() in protected:raise ValueError("release manifest path collides with an input or --out")
    if not path.exists() and not path.is_symlink():return
    try:old=json.loads(path.read_text(encoding="utf-8"))
    except (OSError,ValueError,RecursionError):old=None
    if not isinstance(old,dict) or old.get("kind")!=RELEASE_KIND:
        raise ValueError("existing file is not a release manifest; refusing to overwrite it")
    path.unlink()
def write_json(path,doc):
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+"\n",encoding="utf8");tmp.replace(path)
def gate(manifest_path,receipt_path,out,release=None):
    root=manifest_path.resolve().parent;errors=[]
    manifest,_=read_json(manifest_path,"manifest",errors)
    receipt,receipt_bytes=read_json(receipt_path,"receipt",errors)
    if release is not None:
        protected={manifest_path.resolve(),receipt_path.resolve(),out.resolve()}
        artifacts=manifest.get("artifacts") if isinstance(manifest,dict) else None
        for item in (artifacts.values() if isinstance(artifacts,dict) else ()):
            try:protected.add(file_bytes(root,item.get("path")))
            except (AttributeError,ValueError,OSError):pass
        try:remove_old_release(release,protected)
        except (ValueError,OSError) as e:errors.append(str(e));release=None
    result=verify_release(manifest,receipt,root);result["errors"]=errors+result["errors"]
    document=None
    if release is not None and not result["errors"]:
        try:document=release_manifest(manifest,receipt_bytes)
        except ValueError as e:result["errors"].append(str(e))
    if result["errors"]:result["status"]="HOLD"
    return result,release,document
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--out",required=True,type=Path)
    sub=p.add_subparsers(dest="op",required=True)
    a=sub.add_parser("audit-drafts");a.add_argument("folder",type=Path)
    a=sub.add_parser("check-ledger");a.add_argument("csv",type=Path)
    a=sub.add_parser("gate");a.add_argument("manifest",type=Path);a.add_argument("receipt",type=Path)
    a.add_argument("--release-manifest",type=Path,help="write the exact accepted files, only when ELIGIBLE")
    args=p.parse_args()
    if args.op=="audit-drafts":r=audit(args.folder);bad=bool(r["structural_hold"] or r["findings"])
    elif args.op=="check-ledger":r=check_ledger(args.csv);bad=bool(r["errors"])
    else:r,release,document=gate(args.manifest,args.receipt,args.out,args.release_manifest);bad=r["status"]=="HOLD"
    write_json(args.out,r)
    if args.op=="gate" and document is not None:write_json(release,document)
    print(json.dumps({k:v for k,v in r.items() if k not in ("rows",)},ensure_ascii=False));return 2 if bad else 0
if __name__=="__main__":sys.exit(main())
