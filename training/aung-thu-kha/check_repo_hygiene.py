"""CI guard for training: code plus exactly two explicitly public review fixtures."""
import hashlib,json,re,subprocess,sys
from pathlib import Path
# Explicit owner-authorized public 8-second review fixtures. Any other audio remains blocked.
PUBLIC_REVIEW_CLIPS = {
 "training/asr-burmese/review-clips/1.104_2841_2849.wav": ("91f883d5d9df578dd23e68fe3ebad14833aeb56c4648c077580959ec0dc27584", 256078),
 "training/asr-burmese/review-clips/1.156_3521_3529.wav": ("5b0fbbabde00407a69356be3d44c5a89b66f4f9b9519c43bea8229a1f9a56cd4", 256078),
}
def check(root,paths):
 errors=[]
 for path in paths:
  q=Path(path)
  if not path.startswith("training/"):continue
  if path in PUBLIC_REVIEW_CLIPS:
   expected_sha,expected_size=PUBLIC_REVIEW_CLIPS[path]
   target=root/q
   if not target.is_file() or target.is_symlink() or target.stat().st_size!=expected_size or hashlib.sha256(target.read_bytes()).hexdigest()!=expected_sha:
    errors.append("approved public fixture mismatch: "+path)
   continue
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
 errors=check(root,[p for p in paths if p]);print("\n".join(errors) or "Training hygiene OK (code and exact approved fixtures)");sys.exit(2 if errors else 0)
