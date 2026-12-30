"""Create immutable private EN->VI job manifests from explicitly reviewed EN exports.
No network or generation. Single designated queue producer; worker is independent.
An arriving source file is NOT approval. Require a separate reviewed manifest.
"""
from pathlib import Path
import argparse, csv, hashlib, json, re, unicodedata
from aon_envi_drive_worker import canonical,job_name,job_validate,marker_counts,markers,mask_marker_runs,original_source,read,require,sha,structure,target_structure,write
ID=re.compile(r"P\d{3}")
H=re.compile(r"(?m)^(?:\[(P\d{3}) (EN|END)\]|(P\d{3}) (EN|END))[ \t]*\r?$")
def id_list(value,label):
    require(isinstance(value,list) and all(isinstance(x,str) and ID.fullmatch(x) for x in value) and len(value)==len(set(value)),f"Invalid/duplicated {label}")
    return set(value)
def safe_file(root,name):
    require(isinstance(name,str) and name and not Path(name).is_absolute(),"Path must be relative to approved source root")
    p=(root/name).resolve()
    require(p.is_relative_to(root.resolve()) and p.is_file(),"Source path outside approved root or missing")
    return p
def parse_export(text,style):
    require(style in ("BRACKET","BARE_PROVIDER"),"Unknown marker style")
    hits=list(H.finditer(text));require(hits and len(hits)%2==0,"Malformed EN block boundary")
    found=[];prior=-1
    for start,end in zip(hits[::2],hits[1::2]):
        i=start.group(1) or start.group(3);j=end.group(1) or end.group(3)
        require((start.group(2) or start.group(4))=="EN" and (end.group(2) or end.group(4))=="END" and i==j,"Mismatched EN source block")
        require(int(i[1:])>prior,"Duplicate/out-of-order source IDs");prior=int(i[1:])
        require(style=="BARE_PROVIDER" or (start.group(1) and end.group(1)),"Bare IDs require reviewed BARE_PROVIDER style")
        # Full exact marker-delimited source, excluding only exterior separator whitespace.
        source=text[start.start():end.end()]
        require(structure(source,"EN",style=="BARE_PROVIDER")==target_structure([i],"EN"),"Ambiguous block")
        markers(source)
        found.append({"id":i,"start":start.start(),"end":end.end(),"source":source,"style":style})
    # Unexpected prose outside segments is not silently omitted.
    for a,b in zip(hits[1::2],hits[2::2]):
        require(not text[a.end():b.start()].strip(),"Unexpected text between source blocks")
    require(not text[:hits[0].start()].strip() and not text[hits[-1].end():].strip(),"Unexpected text outside source blocks")
    return found
def glossary_map(path):
    p=Path(path)
    if p.suffix.lower()==".json":
        v=read(p);require(isinstance(v,dict),"Glossary JSON must be a term-to-VI object")
    else:
        with p.open(encoding="utf-8-sig",newline="") as f:
            rows=csv.DictReader(f)
            require(rows.fieldnames is not None,"Empty glossary CSV")
            names={unicodedata.normalize("NFC",k.strip()).casefold():k for k in rows.fieldnames}
            a=next((names[k] for k in ("pali","pāli","term","pali_term") if k in names),None)
            b=next((names[k] for k in ("vi","vietnamese","translation_vi","vietnamese_meaning","vi_meaning","target_term") if k in names),None)
            require(a and b,"CSV glossary must declare supported Pali/VI headers")
            v={}
            for row in rows:
                k=(row.get(a) or "").strip();value=(row.get(b) or "").strip()
                if k and value:
                    require(k not in v or v[k]==value,"Conflicting glossary entries")
                    v[k]=value
    require(all(isinstance(k,str) and isinstance(vv,str) and 0<len(k) and 0<len(vv) and len(k)+len(vv)<=1000 for k,vv in v.items()),"Bad glossary entry")
    return v
def context_glossary(text,g):
    s=unicodedata.normalize("NFC",text).casefold()
    matched=[]
    for k,v in g.items():
        term=unicodedata.normalize("NFC",k).casefold()
        if re.search(r"(?<!\w)"+re.escape(term)+r"(?!\w)",s):
            matched.append((k,v))
    # Keep contextual terms only; don't send entire dictionary. Fail rather than truncate.
    require(len(matched)<=80,"Too many context terms; split source")
    return dict(sorted(matched))
def existing(root,talk):
    occupied={};source_by_id={};queue=root/"queue";state=root/"state"
    for p in sorted(queue.glob("JOB_*.json")):
        j=job_validate(read(p));require(p.name==job_name(j),"Queue filename mismatch")
        if j["talk"]!=talk:continue
        for x in parse_export(original_source(j),j.get("marker_style","BRACKET")):
            i=x["id"];require(i not in occupied,"Existing overlapping queue items")
            occupied[i]=p.name;source_by_id[i]=x["source"]
    history={}
    for p in sorted(state.glob("JOB_*.json")):
        r=read(p);require(p.name==r.get("job_name") and isinstance(r.get("ids"),list),"Corrupt worker state")
        if r.get("talk")!=talk:continue
        for i in id_list(r["ids"],"history IDs"):
            require(i not in history,"Existing overlapping history")
            history[i]=p.name
            require(i not in occupied or occupied[i]==p.name,"Queue/history conflict")
    return occupied,source_by_id,history
def build(manifest,source_root,queue_root,glossary,group_size=3,commit=False):
    require(manifest.get("schema")==1 and manifest.get("task")=="EN_TO_VI" and manifest.get("reviewed_for_queue") is True,"Explicit reviewed EN manifest required")
    talk=manifest.get("talk","");require(re.fullmatch(r"1\.\d{3}",talk) is not None,"Wrong talk")
    require(type(group_size) is int and 2<=group_size<=4,"Group size must be 2..4")
    source_root=Path(source_root).resolve();root=Path(queue_root).resolve()
    require(all((root/p).is_dir() for p in ("queue","state","results")),"Wrong dedicated queue")
    eligible=id_list(manifest.get("eligible_ids"),"eligible IDs")
    privacy=id_list(manifest.get("excluded_privacy_ids"),"excluded privacy IDs")
    completed=id_list(manifest.get("already_completed_vi_ids"),"already-completed VI IDs")
    require(not eligible.intersection(privacy|completed),"Conflicting eligible and excluded/completed IDs")
    require(not privacy.intersection(completed),"Conflicting privacy and completed IDs")
    files=manifest.get("sources");require(isinstance(files,list) and files,"No reviewed source files")
    exact={};raws={}
    for f in files:
        p=safe_file(source_root,f["path"]);data=p.read_bytes()
        require(sha(data)==f.get("sha256"),"English export source SHA mismatch")
        style=f.get("marker_style","BRACKET");raw=data.decode("utf-8")
        require(p not in raws,"Duplicate source file")
        raws[p]=raw
        for x in parse_export(raw,style):
            i=x["id"];require(i not in exact,"Duplicate source segment across exports")
            exact[i]={**x,"file":p}
    require((eligible|privacy|completed)<=set(exact),"Manifest cites absent source IDs")
    # No implicit permission: every source segment must be reviewed/classified.
    require(set(exact)==eligible|privacy|completed,"Unclassified EN source segment")
    lock=root/"state"/"SINGLE_ENQUEUE_PRODUCER_LOCK"
    try:lock.mkdir()
    except FileExistsError:raise RuntimeError("Enqueue producer lock exists; reconcile before retry")
    try:
        occ,old,history=existing(root,talk)
        skipped=[]
        for i in sorted(eligible):
            if i in occ:
                require(exact[i]["source"]==old[i],"Existing queued segment differs from reviewed English; hold")
                skipped.append(i)
            elif i in history:
                raise ValueError("History-only eligible overlap; review previous receipt before enqueue")
        pending=sorted(eligible-set(skipped),key=lambda i:int(i[1:]))
        # Build groups of contiguous IDs from the same exact export. Do not cross
        # gaps, excluded IDs, completed IDs, file boundaries or provider styles.
        groups=[]
        for i in pending:
            x=exact[i]
            if (not groups or len(groups[-1])>=group_size or
                int(i[1:])!=int(groups[-1][-1][1:])+1 or
                x["file"]!=exact[groups[-1][-1]]["file"]):
                groups.append([])
            groups[-1].append(i)
        jobs=[]
        for ids in groups:
            a,b=exact[ids[0]],exact[ids[-1]];s=raws[a["file"]][a["start"]:b["end"]]
            style=a["style"];u,r=marker_counts(s,style=="BARE_PROVIDER")
            sanitized,mp=mask_marker_runs(s)
            j={"schema":1,"task":"EN_TO_VI","talk":talk,"ids":ids,"source_sha256":sha(sanitized.encode("utf-8")),"source_text":sanitized,"marker_style":style,
               "glossary_vi":context_glossary(sanitized,glossary),"expected_uncertain":u,"expected_recitation":r}
            if mp:
                j["original_source_sha256"]=sha(s.encode("utf-8"));j["marker_map"]=mp
            # A bare privacy label may appear inline in provider exports.
            require(re.search(r"(?mi)(?:\bPRIVACY\s*[:—-]|\bPRIVATE\s+(?:REVIEW|REPORT)\b)",s) is None,"Possible privacy marker in eligible source; hold")
            if style=="BARE_PROVIDER":
                require(re.search(r"\bUNCERTAIN\b(?![ \t]*:)",s) is None,"Malformed bare uncertainty marker")
            job_validate(j);jobs.append(j)
        names=[job_name(j) for j in jobs]
        require(len(names)==len(set(names)),"Generated duplicate manifests")
        # Validate ALL pending jobs before any writes. Immutable final names.
        if commit:
            for name,j in zip(names,jobs):
                p=root/"queue"/name
                require(not p.exists(),"Queue target appeared; stop without overwrite")
                write(p,j)
                require(job_validate(read(p))==j,"Queue write verification failed")
        return {"talk":talk,"staged":len(jobs) if commit else 0,"planned":len(jobs),"skipped_existing_ids":skipped,"excluded_privacy_ids":sorted(privacy),
                "already_completed_vi_ids":sorted(completed),"jobs":[{"job_name":job_name(j),"source_sha256":j["source_sha256"],"original_source_sha256":j.get("original_source_sha256",j["source_sha256"]),"ids":j["ids"]} for j in jobs]}
    finally:lock.rmdir()
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reviewed-manifest",required=True);ap.add_argument("--source-root",required=True)
    ap.add_argument("--queue-root",required=True);ap.add_argument("--glossary",required=True)
    ap.add_argument("--group-size",type=int,default=3);ap.add_argument("--commit",action="store_true")
    a=ap.parse_args()
    print(json.dumps(build(read(Path(a.reviewed_manifest)),a.source_root,a.queue_root,glossary_map(a.glossary),a.group_size,a.commit),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
