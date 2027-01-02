"""Generate the three AON reference views from existing content repo sources.
No invented definitions or automatic substitutions. Inputs must be a pinned checkout.
"""
import argparse,csv,hashlib,json,re,unicodedata
from pathlib import Path

def key(s):return unicodedata.normalize("NFC",s.strip()).casefold()
def git_sha(p):
 b=p.read_bytes();return hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()
def translation_references(text):
 """Read the dedicated meaning-only list without adding UI/TTS flashcards."""
 marker="export const PALI_TRANSLATION_REFERENCES = "
 if text.count(marker)!=1:raise ValueError("translation-only canonical references missing or ambiguous")
 raw=text.split(marker,1)[1].split(" as const;",1)[0]
 rows=json.loads(raw)
 if not isinstance(rows,list) or not rows:raise ValueError("empty translation-only references")
 seen=set()
 for r in rows:
  if not isinstance(r,dict) or set(r)!={"pali","englishTerm","vietnameseTerm","source","note"}:
   raise ValueError("invalid translation-only reference schema")
  if not all(isinstance(v,str) and v.strip() and not any(c in v for c in "\t\r\n") for v in r.values()):
   raise ValueError("invalid translation-only reference value")
  if not r["source"].startswith("https://") or key(r["pali"]) in seen:
   raise ValueError("invalid source or duplicate translation-only reference")
  seen.add(key(r["pali"]))
 return rows

def produce(content,out):
 sources={k:content/p for k,p in {"burmese":"training/burmese_corrections.jsonl","pali_curated":"src/data/paliGlossary.ts","pali_extracted":"src/data/paliExtracted.json"}.items()}
 for p in sources.values():
  if not p.is_file():raise ValueError(f"Missing reference source: {p.name}")
 out.mkdir(parents=True,exist_ok=True)
 def write(name,header,rows):
  p=out/name;tmp=p.with_suffix(".tmp")
  with tmp.open("w",encoding="utf8",newline="") as f:
   w=csv.writer(f,delimiter="\t",lineterminator="\n");w.writerow(header);w.writerows(rows)
  tmp.replace(p);return len(rows)
 burm=[]
 for i,l in enumerate(sources["burmese"].read_text(encoding="utf8").splitlines(),1):
  if not l.strip():continue
  r=json.loads(l);pair=r.get("phraseChange") or {};a=pair.get("misheard") or r.get("before");b=pair.get("corrected") or r.get("after")
  if not a or not b:continue
  burm.append((a,b,r.get("errorType",""),r.get("note",""),"REFERENCE_ONLY — check context and audio",f"training/burmese_corrections.jsonl:{i}#{git_sha(sources['burmese'])}"))
 text=sources["pali_curated"].read_text(encoding="utf8")
 region=text.split("export const PALI_GLOSSARY: PaliTerm[] = [",1)[1].split("\n];",1)[0]
 terms={}
 for m in re.finditer(r'\bpali:\s*"((?:\\.|[^"\\])*)"\s*,\s*burmese:\s*"((?:\\.|[^"\\])*)"\s*,\s*englishTerm:\s*"((?:\\.|[^"\\])*)"\s*,\s*vietnameseTerm:\s*"((?:\\.|[^"\\])*)"',region):
  pali,my,en,vi=[json.loads('"'+s+'"') for s in m.groups()]
  if key(pali) in terms:raise ValueError("duplicate curated Pāli term")
  terms[key(pali)]=(pali,en,vi,"SITE_CURATED_REFERENCE_NOT_AUDIO",f"src/data/paliGlossary.ts#{git_sha(sources['pali_curated'])}")
 if len(terms)!=len(re.findall(r"^\s+pali:",region,re.M)):raise ValueError("curated parsing incomplete")
 for r in json.loads(sources["pali_extracted"].read_text(encoding="utf8")):
  pali=r.get("pali");en=r.get("englishTerm");vi=r.get("vietnameseTerm")
  if not all(isinstance(x,str) and x.strip() for x in (pali,en,vi)):continue
  if key(pali) not in terms:terms[key(pali)]=(pali,en,vi,"EXTRACTED_UNVERIFIED_REFERENCE",f"src/data/paliExtracted.json#{git_sha(sources['pali_extracted'])}")
 for r in translation_references(text):
  pali=r["pali"]
  if key(pali) in terms:raise ValueError("duplicate translation-only Pāli reference with existing glossary")
  terms[key(pali)]=(pali,r["englishTerm"],r["vietnameseTerm"],"VERIFIED_TEXT_REFERENCE_NOT_AUDIO",f"src/data/paliGlossary.ts#{git_sha(sources['pali_curated'])}; {r['source']}")
 if not burm or not terms:raise ValueError("no usable references")
 stats={}
 stats["burmese_common_errors.tsv"]=write("burmese_common_errors.tsv",["misheard","candidate","type","note","status","source"],burm)
 for lang,idx in (("en",1),("vi",2)):
  name=f"pali_to_{lang}.tsv";stats[name]=write(name,["pali",lang,"status","source"],[(t[0],t[idx],t[3],t[4]) for t in sorted(terms.values(),key=lambda t:key(t[0]))])
 return stats
if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("content",type=Path);p.add_argument("out",type=Path);a=p.parse_args();print(json.dumps(produce(a.content,a.out),ensure_ascii=False))
