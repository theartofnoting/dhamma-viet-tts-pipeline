"""Colab input fetcher; explicitly pinned AON Git blobs + authorized Drive files.
No Gemini generation (no key). Run with google-auth default authorized Drive READONLY.
CSV: talk_id,audio_id,audio_sha256,raw_doc_id,git_ref,en_blob_sha,vi_blob_sha,source_mapping_verified,allow_audio_review,ranges
Native RAW exported once; byte hash recorded; exact Drive source ID preserved in receipt.
"""
import argparse,csv,hashlib,json,io,re,urllib.request
from pathlib import Path
from aon_flash_review import sha_file,write_json
def git_blob(b): return hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("inventory");p.add_argument("dest");a=p.parse_args()
    import google.auth
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload
    credentials,_=google.auth.default(scopes=["https://www.googleapis.com/auth/drive.readonly"])
    drive=build("drive","v3",credentials=credentials,cache_discovery=False)
    dest=Path(a.dest).resolve(); dest.mkdir(parents=True,exist_ok=True)
    manifest=[]; holds=[]; receipt=[]
    with open(a.inventory,encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            tid=r["talk_id"]
            try:
                if not re.fullmatch(r"\d\.\d{3}",tid): raise ValueError("invalid talk")
                if not all(r.get(k,"").lower()=="true" for k in ("source_mapping_verified","allow_audio_review")): raise ValueError("mapping / review permission not verified")
                if not re.fullmatch(r"[0-9a-f]{40}",r["git_ref"]): raise ValueError("pin exact git commit")
                if not re.fullmatch(r"[0-9a-f]{64}",r["audio_sha256"]): raise ValueError("pin exact audio SHA256")
                folder=dest/tid; folder.mkdir(exist_ok=True)
                au=folder/"original.mp3"; raw=folder/"raw.txt"
                meta=drive.files().get(fileId=r["audio_id"],fields="id,name,mimeType,size,sha256Checksum,trashed").execute()
                # identity is independently pinned; filename alone never establishes equivalence.
                if meta.get("trashed") or meta.get("mimeType")!="audio/mpeg": raise ValueError("audio type or state mismatch")
                if meta.get("sha256Checksum") and meta["sha256Checksum"]!=r["audio_sha256"]: raise ValueError("Drive SHA mismatch")
                if not au.exists() or sha_file(au)!=r["audio_sha256"]:
                    tmp=au.with_suffix(".part")
                    with tmp.open("wb") as h:
                        dl=MediaIoBaseDownload(h,drive.files().get_media(fileId=r["audio_id"]),chunksize=1024*1024)
                        done=False
                        while not done: _,done=dl.next_chunk()
                    if sha_file(tmp)!=r["audio_sha256"]: raise ValueError("downloaded audio hash mismatch")
                    tmp.replace(au)
                rm=drive.files().get(fileId=r["raw_doc_id"],fields="id,name,mimeType,modifiedTime,trashed").execute()
                if rm.get("trashed") or rm.get("mimeType")!="application/vnd.google-apps.document": raise ValueError("native RAW missing")
                raw_bytes=drive.files().export(fileId=r["raw_doc_id"],mimeType="text/plain").execute()
                if not isinstance(raw_bytes,bytes): raise ValueError("RAW export not bytes")
                raw.write_bytes(raw_bytes)
                row={"talk_id":tid,"audio":str(au),"audio_sha256":sha_file(au),"raw":str(raw),"raw_sha256":sha_file(raw),
                     "source_mapping_verified":True,"allow_audio_review":True}
                for lang,suffix in (("en","eng"),("vi","viet")):
                    blob=r[lang+"_blob_sha"]
                    if not re.fullmatch(r"[0-9a-f]{40}",blob): raise ValueError("pin blob")
                    url=f"https://raw.githubusercontent.com/theartofnoting/dhamma_content/{r['git_ref']}/training/translation-drafts/aung-thu-kha/20270101/{tid}_Dhamma_Talk_{suffix}.txt"
                    fpath=folder/(lang+".txt")
                    if not fpath.exists() or git_blob(fpath.read_bytes())!=blob:
                        with urllib.request.urlopen(url,timeout=60) as resp: b=resp.read()
                        if git_blob(b)!=blob: raise ValueError("Git blob mismatch")
                        fpath.write_bytes(b)
                    row[lang]=str(fpath);row[lang+"_sha256"]=sha_file(fpath)
                if r.get("ranges","").strip(): row["ranges"]=json.loads(r["ranges"])
                manifest.append(row);receipt.append({"talk_id":tid,"Drive_audio":meta,"Drive_raw":rm,"git_ref":r["git_ref"],"EN_blob":r["en_blob_sha"],"VI_blob":r["vi_blob_sha"],"manifest":row})
            except Exception as exc: holds.append({"talk_id":tid,"status":"HOLD_SOURCE","error_type":type(exc).__name__,"reason":str(exc)})
    write_json(dest/"manifest.json",manifest);write_json(dest/"input_receipts_PRIVATE.json",receipt);write_json(dest/"input_holds_PRIVATE.json",holds);print(f"Prepared {len(manifest)} source-pinned talks; HOLD {len(holds)}. No Gemini API calls.")
if __name__=="__main__":main()
