#!/usr/bin/env python3
"""Apply a reviewed paired EN/VI exact delta to a NEW private candidate.

No semantics, ASR, API, ledger, source edits or publication. The review spec
is prepared independently of this compiler. A candidate is never accepted by
its author merely because the structural replay passes.
"""
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import verify_exact_delta as oldgate

SHA=re.compile(r"[0-9a-f]{64}")
SPAN=re.compile(r"(?:P|C(?:NEW|TAIL)?)\d{3}")
CHEAD=re.compile(r"^(?:##[ \t]+|\[)?(C(?:NEW|TAIL)?\d{3})(?=[ \t]|\|)")
DECOR=re.compile(r"^[ \t]*(C(?:NEW|TAIL)?\d{3})[ \t]+—[ \t]+Span[ \t]+")
IDHEAD=re.compile(r"^ID:[ \t]*(C(?:NEW|TAIL)?\d{3})[ \t]+\|[ \t]+SPAN:")
RANGE=re.compile(r"\[(\d+)\s*,\s*(\d+)\)")
RAW_NUM=re.compile(r"\b[0-9a-f]{64}\b")
UNC=re.compile(r"\\?\[UNCERTAIN(?::[^\[\]\r\n]*)?\\?\]")
REC=re.compile(r"\\?\[ORIGINAL RECITATION[^\[\]\r\n]*\\?\]")
REPO=Path(__file__).resolve().parents[2]
NO_PASS={"audio_pass":False,"role_pass":False,"rights_pass":False,
         "tts_pass":False,"publication_pass":False,"training_eligible":False}

class Block(ValueError):pass
def need(x,msg):
    if not x:raise Block(msg)
def digest(b):return hashlib.sha256(b).hexdigest()
def pin(s):need(isinstance(s,str) and SHA.fullmatch(s) and s!="0"*64,"INVALID_SHA");return s
def private(path):
    p=Path(path).expanduser().resolve()
    need(p!=REPO and REPO not in p.parents,"PRIVATE_PATH_INSIDE_REPO")
    return p
def read_pin(path,h):
    b=private(path).read_bytes()
    need(digest(b)==pin(h),"FILE_SHA_MISMATCH")
    return b
def load_pin(ref,base):
    need(type(ref) is dict and set(ref)=={"path","sha256"},"INVALID_FILE_REFERENCE")
    return read_pin(base/ref["path"],ref["sha256"])
def no_dups(pairs):
    d={}
    for k,v in pairs:
        need(k not in d,"DUPLICATE_JSON_KEY");d[k]=v
    return d
def parse_json(b):return json.loads(b.decode("utf-8"),object_pairs_hook=no_dups)
def markers(s,pattern,token):
    v=[m.group() for m in pattern.finditer(s)]
    need(len(v)==s.count(token),"UNSUPPORTED_OR_MALFORMED_MARKER")
    return v
def unc(s):return markers(s,UNC,"UNCERTAIN")
def rec(s):return markers(s,REC,"ORIGINAL RECITATION")
def utf16_slice(s,a,b):
    data=s.encode("utf-16-le")
    need(0<=a<b<=len(data)//2,"RAW_RANGE_OUT_OF_BOUNDS")
    try:return data[2*a:2*b].decode("utf-16-le")
    except UnicodeError:raise Block("UTF16_BOUNDARY_SPLITS_CHARACTER")
def raw_slice(s,a,b,unit):
    need(type(a) is int and type(b) is int,"INVALID_RAW_RANGE")
    if unit=="UTF16":return utf16_slice(s,a,b)
    need(unit=="CODEPOINT" and 0<=a<b<=len(s),"RAW_RANGE_OUT_OF_BOUNDS")
    return s[a:b]
def interval(v):
    need(type(v) is list and len(v)==2 and all(type(x) in (int,float) and math.isfinite(x) for x in v)
         and 0<=v[0]<v[1],"INVALID_CLOCK")
    return tuple(v)
def parse_spans(text):
    # Reuse the established strict P parser. For current C drafts require
    # exact raw range and SHA in each known C header, not approximate slicing.
    lines=text.splitlines(keepends=True); found=[]; p=0; i=0
    while i<len(lines):
        line=lines[i]; d=DECOR.match(line); ident=IDHEAD.match(line); m=CHEAD.match(line)
        if d:
            need(i+1<len(lines),"MISSING_C_ID_HEADER")
            nextline=lines[i+1]; ident=IDHEAD.match(nextline)
            need(ident and ident.group(1)==d.group(1),"C_DECOR_ID_MISMATCH")
            ran1=RANGE.search(line);ran=RANGE.search(nextline);hashes=RAW_NUM.findall(nextline)
            need(ran1 is not None and ran is not None and ran1.groups()==ran.groups() and len(hashes)==1,
                 "C_DECOR_RANGE_OR_SHA_MISMATCH")
            h=line+nextline;found.append((d.group(1),p,p+len(h),
                (int(ran.group(1)),int(ran.group(2))),hashes[0],h))
            p+=len(h);i+=2;continue
        if ident or m:
            ran=RANGE.search(line); hashes=RAW_NUM.findall(line)
            need(ran is not None and len(hashes)==1,"UNSUPPORTED_C_HEADER_RANGE_OR_SHA")
            found.append(((ident or m).group(1),p,p+len(line),(int(ran.group(1)),int(ran.group(2))),hashes[0],line))
        p+=len(line);i+=1
    if not found:
        spans,order,style,language=oldgate.parse(text)
        return "P",spans,order,{},language
    need(not any(oldgate.HEADER.fullmatch(x.rstrip("\r\n")) or oldgate.ESC.fullmatch(x.rstrip("\r\n")) for x in lines),
         "MIXED_C_P_LAYOUT")
    order=[x[0] for x in found];need(len(order)==len(set(order)),"DUPLICATE_C_SPAN")
    spans={};meta={}
    for i,(sid,start,body,raw,sh,header) in enumerate(found):
        end=found[i+1][1] if i+1<len(found) else len(text)
        spans[sid]=(body,end);meta[sid]=(raw,sh,header)
    return "C",spans,order,meta,None
def strict_scope(spec,ids):
    for k in ("allowed_spans","held_spans"):
        v=spec[k];need(type(v) is list and len(v)==len(set(v)) and all(isinstance(x,str) and SPAN.fullmatch(x) for x in v),"INVALID_SPAN_ALLOWLIST")
    allowed=set(spec["allowed_spans"]);held=set(spec["held_spans"])
    need(allowed and not allowed&held and allowed|held<=set(ids),"INVALID_ALLOWED_OR_HELD_SPANS")
    return allowed,held
def evidence(e,base,audio):
    need(e["mode"] in {"EXACT_SAME_WAV","CONTEXTUAL_REVIEWED"},"INVALID_EVIDENCE_MODE")
    clip=interval(e["clip_sec"]); clip_sha=pin(e["clip_sha256"])
    tiny=parse_json(load_pin(e["tiny"],base));scribe=parse_json(load_pin(e["scribe"],base))
    sr=scribe.get("receipt",{})
    need(scribe.get("request_status")==200 and sr.get("model_id")=="scribe_v3" and sr.get("source_sha256")==audio and sr.get("clip_sha256")==clip_sha,
         "SCRIBE_SOURCE_OR_CLIP_MISMATCH")
    need(interval([sr.get("start_s"),sr.get("end_s")])==clip,"SCRIBE_CLOCK_MISMATCH")
    tm=tiny.get("model",tiny.get("engine"))
    if isinstance(tm,dict):tm=tm.get("engine")
    need(isinstance(tm,str) and "tinyasr" in tm.lower(),"WRONG_TINY_RECEIPT_ENGINE")
    need(tiny.get("source_sha256",tiny.get("audio_sha256"))==audio or tiny.get("audio_sha256")==audio,
         "TINY_SOURCE_MISMATCH")
    # This validates receipt identity/clock only, not ASR correctness.
    if e["mode"]=="EXACT_SAME_WAV":
        need(tiny.get("clip_sha256")==clip_sha,"TINY_WAV_SHA_MISMATCH")
        tw=tiny.get("clip_original_sec",tiny.get("clip_original_s",tiny.get("window")))
        need(interval(tw)==clip,"TINY_CLOCK_MISMATCH")
    else:
        tw=tiny.get("window",tiny.get("clip_original_sec",tiny.get("clip_original_s",
                        tiny.get("search_window_sec"))))
        a,b=interval(tw);need(a<=clip[0]<clip[1]<=b,"CONTEXTUAL_CLOCK_NOT_CONTAINED")
        pin(tiny.get("pcm_sha256",tiny.get("decoded_pcm_sha256")))
    for d in (tiny,sr,scribe):
        need(not d.get("holds") and not any(d.get(k) is True for k in
             ("role_hold","privacy_hold","rights_hold","chant_hold","audio_pass","tts_pass","publication_pass")),
             "EVIDENCE_HOLD_OR_UNSUPPORTED_PASS")
        need(not any("HOLD" in str(d.get(k,"")).upper() for k in ("scope_status","role_status","privacy_status","rights_status","chant_status")),"EVIDENCE_HOLD")
    locator=e.get("target_locator")
    need(isinstance(locator,str) and locator.strip(),"MISSING_EVIDENCE_TARGET_LOCATOR")
    if "raw_offset" in tiny:
        need(locator==("RAW"+str(tiny["raw_offset"])),"TINY_RAW_TARGET_LOCATOR_MISMATCH")
    else:
        need(isinstance(e.get("reviewed_mapping_ref"),str) and e["reviewed_mapping_ref"].strip(),"MISSING_INDEPENDENT_CLIP_TO_RAW_MAPPING")
    return {"mode":e["mode"],"target_locator":locator,"clip_sec":list(clip),"clip_sha256":clip_sha,
            "tiny_sha256":e["tiny"]["sha256"],"scribe_sha256":e["scribe"]["sha256"]}
def unique(body,needle):
    need(isinstance(needle,str) and needle,"EMPTY_EDIT")
    i=body.find(needle);need(i>=0 and body.find(needle,i+1)<0,"AMBIGUOUS_EDIT")
    return i
def replay(s,spans,edits,reverse=False):
    ops=[]
    for e in edits:
        if reverse:a,b=e["after"],e["before"]
        else:a,b=e["before"],e["after"]
        need(isinstance(b,str) and b and a!=b,"EMPTY_OR_NOOP_EDIT")
        start,end=spans[e["span"]]
        i=start+unique(s[start:end],a);ops.append((i,i+len(a),b))
    ops.sort();need(all(a[1]<=b[0] for a,b in zip(ops,ops[1:])),"OVERLAPPING_EDITS")
    for a,b,c in reversed(ops):s=s[:a]+c+s[b:]
    return s
def compile_candidate(raw_path,en_path,vi_path,spec_path,out_dir):
    base=private(spec_path).parent
    spec_bytes=private(spec_path).read_bytes();spec=parse_json(spec_bytes)
    need(spec["approval"]=="INDEPENDENT_REVIEWED_EXACT_EDITS_ONLY","MISSING_INDEPENDENT_REVIEW_APPROVAL")
    need(spec.get("owner_scope_ref") and spec.get("reviewer_id"),"MISSING_OWNER_OR_INDEPENDENT_REVIEW")
    load_pin(spec["review_receipt"],base)
    talk=spec["talk"];need(isinstance(talk,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,60}",talk),"INVALID_TALK_ID")
    raw=read_pin(raw_path,spec["raw_sha256"]).decode("utf-8")
    unit=spec["raw_offset_unit"];need(unit in {"UTF16","CODEPOINT"},"INVALID_RAW_OFFSET_UNIT")
    audio=pin(spec["source_audio_sha256"])
    inputs={"EN":read_pin(en_path,spec["lanes"]["EN"]["before_sha256"]),
            "VI":read_pin(vi_path,spec["lanes"]["VI"]["before_sha256"])}
    parsed={k:parse_spans(v.decode("utf-8")) for k,v in inputs.items()}
    need(parsed["EN"][0]==parsed["VI"][0] and parsed["EN"][2]==parsed["VI"][2],"LANE_SPAN_ORDER_MISMATCH")
    if parsed["EN"][0]=="P":
        need(parsed["EN"][4] in (None,"EN") and parsed["VI"][4] in (None,"VI"),"LANE_LANGUAGE_MISMATCH")
    allowed,held=strict_scope(spec,parsed["EN"][2])
    hr=spec["held_raw_ranges"];need(type(hr) is list,"INVALID_HELD_RAW_RANGES")
    for x in hr:
        need(type(x) is list and len(x)==2,"INVALID_HELD_RAW_RANGE")
        raw_slice(raw,x[0],x[1],unit)
    edits=spec["edits"];need(type(edits) is list and edits,"NO_EDITS")
    seen=set();scopes=set();pairs={"EN":[],"VI":[]};proof=[]
    for e in edits:
        sid=e["span"];target=e["target_id"]
        need(isinstance(target,str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,150}",target) and sid in allowed and sid not in held and target not in seen,"OUTSIDE_SCOPE_OR_DUPLICATE_TARGET");seen.add(target)
        need(e["scope_status"]=="OWNER_APPROVED_ORDINARY_LECTURE" and e["holds"]==[],"EDIT_SCOPE_HOLD")
        loc=e["raw_locator"];a,b=loc["span"];slice_text=raw_slice(raw,a,b,unit)
        need(digest(slice_text.encode("utf-8"))==pin(loc["span_sha256"]),"RAW_SLICE_SHA_MISMATCH")
        need(all(b<=h[0] or h[1]<=a for h in hr),"RAW_SPAN_OVERLAPS_HELD_RANGE")
        x,y=loc["literal_range"];need(a<=x<y<=b and raw_slice(raw,x,y,unit)==loc["literal"],"RAW_LITERAL_OR_LOCATOR_MISMATCH")
        if parsed["EN"][0]=="C":
            for k in ("EN","VI"):
                m=parsed[k][3][sid]
                need(m[0]==(a,b) and m[1]==loc["span_sha256"],"C_HEADER_RAW_PIN_MISMATCH")
        ev=evidence(e["evidence"],base,audio)
        numeric_loc=re.fullmatch(r"RAW(\d+)",ev["target_locator"])
        if numeric_loc and int(numeric_loc.group(1))!=x:
            need(e["evidence"].get("reviewed_mapping_ref"),"CLIP_TARGET_DIFFERS_FROM_RAW_LITERAL_WITHOUT_REVIEWED_MAPPING")
        stable=(sid,x,y,ev["target_locator"])
        need(stable not in scopes,"DUPLICATE_RAW_TARGET_SCOPE");scopes.add(stable)
        proof.append({"target_id":target,"span":sid,"raw_locator":loc,"evidence":ev})
        for k in ("EN","VI"):
            pair=e[k];need(type(pair) is dict and set(pair)=={"before","after"},"MISSING_PAIRED_LANE_EDIT")
            pairs[k].append({"span":sid,**pair})
    candidates={};lane_results={}
    for k in ("EN","VI"):
        old=inputs[k].decode("utf-8");style,spans,order,meta,_=parsed[k]
        new=replay(old,spans,pairs[k]);nb=new.encode("utf-8")
        nstyle,nspans,norder,nmeta,_=parse_spans(new)
        need(style==nstyle and order==norder and meta==nmeta,"HEADER_OR_SPAN_CHANGED")
        need(replay(new,nspans,pairs[k],True).encode("utf-8")==inputs[k],"REVERSE_REPLAY_MISMATCH")
        need(rec(old)==rec(new),"RECITATION_CHANGED")
        decl=spec["lanes"][k].get("uncertainty_changes",{})
        need(type(decl) is dict and set(decl)<=allowed,"INVALID_UNCERTAINTY_DECLARATION")
        used=set()
        for sid in order:
            a,b=spans[sid];c,d=nspans[sid]
            o,n=old[a:b],new[c:d]
            need(rec(o)==rec(n),"SPAN_RECITATION_CHANGED")
            u,v=unc(o),unc(n)
            if u!=v:
                need(sid in decl and decl[sid]=={"before":u,"after":v} and len(v)>=len(u),"UNDECLARED_OR_DECREASED_UNCERTAINTY")
                used.add(sid)
        need(used==set(decl),"UNUSED_UNCERTAINTY_DECLARATION")
        if spec["lanes"][k].get("expected_after_sha256"):
            need(digest(nb)==pin(spec["lanes"][k]["expected_after_sha256"]),"EXPECTED_CANDIDATE_SHA_MISMATCH")
        if style=="P":
            oldgate.verify(inputs[k],nb,{"before_sha256":digest(inputs[k]),"after_sha256":digest(nb),
                           "allowed_spans":spec["allowed_spans"],"held_spans":spec["held_spans"],
                           "edits":pairs[k],"uncertainty_changes":decl})
        candidates[k]=nb
        lane_results[k]={"before_sha256":digest(inputs[k]),"after_sha256":digest(nb),
                         "reverse_sha256":digest(inputs[k]),"edits":len(pairs[k]),
                         "uncertainty_before":len(unc(old)),"uncertainty_after":len(unc(new)),
                         "recitation_count":len(rec(old))}
    receipt={"status":"PRIVATE_STRUCTURAL_CANDIDATE_PENDING_INDEPENDENT_READBACK",
             "talk":talk,"spec_sha256":digest(spec_bytes),"raw_sha256":spec["raw_sha256"],
             "source_audio_sha256":audio,"review_receipt_sha256":spec["review_receipt"]["sha256"],
             "owner_scope_ref":spec["owner_scope_ref"],"proof":proof,"lanes":lane_results,**NO_PASS}
    out=private(out_dir);need(not out.exists(),"OUTPUT_EXISTS_NO_OVERWRITE")
    out.mkdir(parents=True)
    for k,b in candidates.items():
        path=out/(k+"_candidate.txt")
        with path.open("xb") as f:f.write(b)
        need(path.read_bytes()==b,"OUTPUT_READBACK_MISMATCH")
    data=(json.dumps(receipt,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode("utf-8")
    with (out/"receipt.json").open("xb") as f:f.write(data)
    need((out/"receipt.json").read_bytes()==data,"RECEIPT_READBACK_MISMATCH")
    return receipt
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("raw");p.add_argument("en");p.add_argument("vi");p.add_argument("spec");p.add_argument("out")
    a=p.parse_args()
    try:
        r=compile_candidate(a.raw,a.en,a.vi,a.spec,a.out)
        print(json.dumps({"status":r["status"],"lanes":r["lanes"]},ensure_ascii=False))
        return 0
    except (Block,oldgate.Reject,KeyError,OSError,TypeError,ValueError,UnicodeError):
        # Do not print private raw strings or paths.
        print(json.dumps({"status":"BLOCK","reason":"PIN_SCOPE_REPLAY_OR_INPUT_CHECK_FAILED"}))
        return 2
if __name__=="__main__":raise SystemExit(main())
