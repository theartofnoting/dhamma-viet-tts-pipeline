"""Conservative offline review-queue filter; never edits source or certifies audio.
Usage: context_filter.py --queue REPORT.csv --drafts DIR --out NEW.csv.
Queue must pin EN/VI SHA256 and exact offsets; raw source and all ambiguous items stay HOLD.
"""
import argparse,csv,hashlib,re
from pathlib import Path
from collections import Counter

MY=r"\u1000-\u109f\ua9e0-\ua9ff\uaa60-\uaa7f"
RUN=rf"[{MY}]+"
SOURCE_RULES=(
 ("EXPLICIT_UNCERTAIN_UNBRACKETED",re.compile(rf"(?i)\bUNCERTAIN\s*:[ \t]*{RUN}(?:[ \t၊။/…–—-]+{RUN})*")),
 ("EXPLICIT_SPELLED_SOURCE",re.compile(r"(?is)\[\s*(?:spelled|written(?: form)?|raw(?: form)?|Burmese(?: spelling)?|phonetic(?: form)?|chữ Miến|viết(?: là)?)\b[^\]\r\n]*\]")),
 ("QUOTED_SOURCE_WITH_NOTE",re.compile(r"""(?is)[“"‘']([^”"’'\r\n]{1,300})[”"’'][ \t]*(?:\[UNCERTAIN\b|\(UNCERTAIN\b)""")),
)
DRAFT=re.compile(r"(?ms)^\[?(?P<id>P\d{3}) (?P<lang>EN|VI)\]?[ \t]*\r?\n(?P<body>.*?)(?=^\[?(?P=id) END\]?[ \t]*\r?$)")
LEGACY=re.compile(r"(?m)^\\\[(P\d{3})\\\][ \t]*\r?$")
REVIEW="REVIEW_SOURCE_QUOTE_OR_LEFTOVER"

def parse_draft(data, lang):
    text=data.decode("utf-8-sig")
    matches=list(DRAFT.finditer(text))
    if matches:
        heads=re.findall(r"(?m)^\[?(P\d{3}) (EN|VI)\]?[ \t]*\r?$",text)
        ends=re.findall(r"(?m)^\[?(P\d{3}) END\]?[ \t]*\r?$",text)
        if len(matches)!=len(heads) or [m["id"] for m in matches]!=ends or any(m["lang"]!=lang for m in matches):
            raise ValueError("invalid draft markers")
        spans=[(m["id"],m["body"]) for m in matches]
    else:
        matches=list(LEGACY.finditer(text))
        if not matches:
            raise ValueError("no known draft markers")
        spans=[(m[1],text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)]) for i,m in enumerate(matches)]
    if len({sid for sid,_ in spans})!=len(spans) or any(not t.strip() for _,t in spans):
        raise ValueError("duplicate or empty span")
    return dict(spans)

def classify(text, a, b):
    if not (0<=a<b<=len(text)):
        raise ValueError("invalid locator")
    for label, pattern in SOURCE_RULES:
        if any(m.start()<=a<b<=m.end() for m in pattern.finditer(text)):
            return label
    return REVIEW

def filter_rows(rows, drafts):
    cache={}
    out=[]
    for r in rows:
        if r["rule"]!="BURMESE_OUTSIDE_EXPLICIT_MARKER":
            continue
        talk,lang,sid=r["talk"],r["lang"],r["span"]
        if not re.fullmatch(r"\d\.\d{3}",talk) or lang not in ("EN","VI") or not re.fullmatch(r"P\d{3}",sid):
            raise ValueError("invalid row locator")
        key=(talk,lang)
        if key not in cache:
            f=drafts/f"{talk}_Dhamma_Talk_{'eng' if lang=='EN' else 'viet'}.txt"
            raw=f.read_bytes()
            cache[key]=(hashlib.sha256(raw).hexdigest(),parse_draft(raw,lang))
        digest,spans=cache[key]
        if digest!=r[f"{lang}_sha256"]:
            raise ValueError("source SHA mismatch")
        t=spans[sid];a,b=int(r["offset_start_in_span"]),int(r["offset_end_in_span"])
        if not (0<=a<b<=len(t)) or t[a:b]!=r["before"]:
            raise ValueError("source locator mismatch")
        status=classify(t,a,b)
        out.append(dict(r,secondary_screen=status,
                        action="KEEP_EXPLICIT_SOURCE_METADATA" if status!=REVIEW else "REVIEW_NOT_DELETE"))
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--queue",type=Path,required=True);p.add_argument("--drafts",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    if a.out.exists():
        raise SystemExit("BLOCK: output already exists")
    with a.queue.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f);fields=list(reader.fieldnames or ());out=filter_rows(reader,a.drafts)
    with a.out.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(fields+["secondary_screen"])));w.writeheader();w.writerows(out)
    print(dict(Counter(r["secondary_screen"] for r in out)))

if __name__=="__main__":
    main()
