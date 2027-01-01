"""CI guard for the code-only training repository. Does not scan or modify private Drive."""
import json,re,subprocess,sys
from pathlib import Path
def check(root,paths):
 errors=[]
 for path in paths:
  q=Path(path)
  if not path.startswith("training/"):continue
  if "data" in q.parts or q.suffix.lower() in (".zip",".mp3",".wav",".flac",".pt",".safetensors",".jsonl",".log",".txt") or "PRIVATE" in path.upper():
   errors.append("unexpected training data: "+path);continue
  if q.suffix.lower()==".csv" and not q.name.endswith("_example.csv"):errors.append("unexpected CSV data: "+path)
  if q.suffix.lower()==".ipynb":
   try:
    n=json.loads((root/q).read_text(encoding="utf8"))
    if any(c.get("outputs") or c.get("execution_count") is not None for c in n["cells"] if c.get("cell_type")=="code"):errors.append("notebook output: "+path)
   except (OSError,ValueError,KeyError):errors.append("invalid notebook: "+path)
  if q.suffix.lower() in (".py",".ipynb",".md",".json",".tsv",".csv"):
   s=(root/q).read_text(encoding="utf8")
   if re.search(r"AIza[0-9A-Za-z_-]{35}|sk-[A-Za-z0-9_-]{24,}|-----BEGIN (?:RSA |EC )?PRIVATE KEY-----",s):errors.append("possible secret: "+path)
 return errors
if __name__=="__main__":
 root=Path.cwd()
 paths=subprocess.check_output(["git","ls-files","-z"]).decode().split("\0")
 errors=check(root,[p for p in paths if p]);print("\n".join(errors) or "Training code-only hygiene OK");sys.exit(2 if errors else 0)
