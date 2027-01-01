"""Create a readable private QA packet from explicitly pinned ZIP members; no sharing."""
import argparse,hashlib,json,re,zipfile
from pathlib import Path
from aon_workflow import digest
def packet(archive,spec,out):
 if digest(archive)!=spec["archive_sha256"]:raise ValueError("archive hash mismatch")
 task=spec["task_key"];scope=spec["scope"];entries=spec["members"]
 if not task or not scope or len(set(scope))!=len(scope) or any(not re.fullmatch(r"P\d{3}",x) for x in scope):raise ValueError("invalid scope")
 expected={(span,lang) for span in scope for lang in ("MY","EN","VI")}
 if {(r["span"],r["lang"]) for r in entries}!=expected or len(entries)!=len(expected):raise ValueError("missing, duplicated or out-of-scope members")
 parts=[f"{task} | PRIVATE | archive SHA256 {spec['archive_sha256']}\nOnly assigned scope; audio/timestamps remain UNKNOWN.\n"]
 with zipfile.ZipFile(archive) as z:
  if len(z.namelist())!=len(set(z.namelist())):raise ValueError("duplicate member names")
  for r in entries:
   info=z.getinfo(r["path"])
   if info.file_size>2_000_000 or not info.filename.endswith(".txt"):raise ValueError("unsupported member")
   b=z.read(info);sha=hashlib.sha256(b).hexdigest()
   if sha!=r["sha256"]:raise ValueError("member hash mismatch")
   parts.append(f"\n===== {r['span']} {r['lang']} | {r['path']} | SHA256 {sha} | {len(b)} bytes =====\n"+b.decode("utf8")+"\n===== END =====\n")
 out.parent.mkdir(parents=True,exist_ok=True)
 if out.exists():raise ValueError("refuse overwrite")
 out.write_text("".join(parts),encoding="utf8",newline="")
 return {"task":task,"members":len(entries),"packet_sha256":digest(out)}
if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("archive",type=Path);p.add_argument("spec",type=Path);p.add_argument("out",type=Path);a=p.parse_args();print(json.dumps(packet(a.archive,json.loads(a.spec.read_text()),a.out)))
