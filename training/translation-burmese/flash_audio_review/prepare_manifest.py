"""Prepare a pinned manifest for existing local/Drive-mounted inputs. No API calls.
CSV columns: talk_id,audio,raw,en,vi,source_mapping_verified,allow_audio_review,ranges.
Check actual IDs/content first; a filename match on its own is not verification.
ranges optional JSON seconds: [[start,end],...]. Blank = complete recording.
"""
import argparse,csv,json
from pathlib import Path
from aon_flash_review import sha_file,write_json
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("csv");p.add_argument("manifest");a=p.parse_args()
    src=Path(a.csv).resolve()
    rows=[];holds=[]
    with src.open(encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            row={"talk_id":r["talk_id"]}
            try:
                for k in ["audio","raw","en","vi"]:
                    p=Path(r[k]);p=p if p.is_absolute() else (src.parent/p).resolve()
                    if not p.is_file(): raise ValueError(f"{k} missing")
                    row[k]=str(p);row[k+"_sha256"]=sha_file(p)
                for k in ["source_mapping_verified","allow_audio_review"]:
                    row[k]=r.get(k,"").strip().lower()=="true"
                if r.get("ranges","").strip(): row["ranges"]=json.loads(r["ranges"])
                if not row["source_mapping_verified"] or not row["allow_audio_review"]: raise ValueError("mapping or permission not verified")
                rows.append(row)
            except Exception as exc: holds.append({"talk_id":row["talk_id"],"status":"HOLD_INPUT","reason":str(exc)})
    out=Path(a.manifest);write_json(out,rows);write_json(out.with_suffix(".holds.json"),holds);print(f"Ready {len(rows)}; holds {len(holds)}; no API calls.")
if __name__=="__main__":main()
