#!/usr/bin/env python3
"""Do one ticket that AON_Phieu_Viec.gs accepted. Runs on GitHub Actions; prints counts only.

  python run_phieu.py --phieu 9.999-20270101T000000Z --out NEWDIR --engine DIR

Always free first: run_error_job.py routes the errors and TinyASR hears them. Gemini only when the ticket pays.
A service account owns no Drive storage: every file written here was created beforehand by the .gs.
"""
import argparse
from datetime import datetime
import io
import json
import math
import os
from pathlib import Path
import re
import sys
import zipfile

from aon_batch_text_review import Block, audit_out, read_json, sha, write_json
import error_router as router
import gemini_listen as gem
import make_ticket as mk
import run_error_job as run
import tinyasr_check

MAX_CLIPS, MAX_SECONDS, MIN_SECONDS, MAX_OUTPUT = 10, 20.0, 5.0, 1024  # per talk, ticket route only
MIN_ANCHORS, MIN_PER_SECOND, EDGE, HELD_GAP = 50, 1.0, 1.0, 5.0
OPEN = ("LECH", "KHONG_RA_CHU", "CHUA_DINH_VI")
RANK = {"HIGH": 0, "CAO": 0, "MEDIUM": 1, "VỪA": 1, "TRUNG BÌNH": 1, "LOW": 2, "THẤP": 2}


class Drive:
    """The files of one job, by name."""

    def __init__(self, call):
        self.call, self.ids, self.job = call, {}, ""

    def find(self, name):
        if name not in self.ids:
            found = run.drive_search(self.call, name)
            if len(found) != 1:
                raise Block("THIEU_HOAC_TRUNG_FILE_TREN_DRIVE")
            self.ids[name] = found[0]
        return self.ids[name]

    def read(self, name):
        return run.drive_get(self.call, self.find(name))

    def write(self, name, data):
        kind = "application/zip" if name.endswith(".zip") else "application/json"
        self.call("PATCH", f"{run.UPLOAD}/{self.find(name)}?uploadType=media&supportsAllDrives=true", data, kind)

    def report(self, **result):
        self.write(f"aon_{self.job}.ket_qua.json", json.dumps(result).encode())

    def stopped(self):
        """The owner's stop flag, read from Drive each time. Anything but a clear "no" means stop."""
        try:
            return json.loads(self.read(f"aon_{self.job}.dung.json"))["dung"] is not False
        except (ValueError, KeyError, TypeError):
            return True


def read_table(data, talk, audio, held):
    """(measured {span: (start, end)}, other span ids) from either format. `audio` is the exact bytes that were timed."""
    try:
        t = json.loads(data.decode("utf-8-sig"))
        if "segments" in t:  # moc_thoi_gian.json of run_error_job.py
            table_talk, audio_sha, limits = t["talk_id"], t["audio_sha256"], None
            rows = {s["span"]: s for s in t["segments"]}
            good, count = "NEO_CHU", "anchors"
        else:
            if t["complete"] is not True:
                raise Block("BANG_CHUA_XONG")
            table_talk, audio_sha, limits = t["talk"], t["source_audio_sha256_joined"], t["range"]
            rows = dict(t["spans"])
            rows.update({k: v for k, v in t.items() if re.fullmatch(r"P\d{3}", k)})
            good, count = "TINYASR_CANDIDATE", "anchor_count"
        if table_talk != talk:
            raise Block("BANG_KHAC_BAI")
        if audio_sha != sha(audio):
            raise Block("SAI_AUDIO_CUA_BANG")
        measured, other, last = {}, [], None
        for sid in sorted(rows):
            row = rows[sid]
            if not re.fullmatch(r"P\d{3}", sid):
                raise Block("BANG_SAI")
            if not isinstance(row, dict) or row.get("startSec") is None or row.get("endSec") is None:
                other.append(sid)
                continue
            if sid in held:
                raise Block("BANG_CO_DOAN_GIU")
            if row["method"] != good:  # estimated times never open a range
                other.append(sid)
                continue
            a, b = row["startSec"], row["endSec"]
            if not (mk.num(a) and mk.num(b) and 0 <= a < b) or limits and not limits[0] <= a < b <= limits[1]:
                raise Block("BANG_SAI")
            if last is not None and a < last - 0.001:
                raise Block("BANG_CHONG_LAN")
            last = b
            if row[count] >= MIN_ANCHORS and row[count] >= MIN_PER_SECOND * (b - a):
                measured[sid] = (a, b)
            else:
                other.append(sid)
    except Block:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise Block("BANG_SAI") from None
    return measured, other


def cut(found, spans, ranges, held_ranges):
    """The part of TinyASR's clip that may be sent: inside ONE measured span, EDGE from its ends. Else None."""
    if not found or found["span"] not in spans:
        return None
    low, high = spans[found["span"]]
    a, b = max(found["a"], low + EDGE), min(found["b"], high - EDGE)
    if ranges:
        inside = [(max(a, x), min(b, y)) for x, y in ranges if min(b, y) > max(a, x)]
        a, b = max(inside, key=lambda r: r[1] - r[0], default=(0, 0))
    for h0, h1 in held_ranges:
        if a < h1 + HELD_GAP and b > h0 - HELD_GAP:
            a, b = (h1 + HELD_GAP, b) if a >= h0 - HELD_GAP else (a, h0 - HELD_GAP)
    if b - a > MAX_SECONDS:  # the quoted words sit in the middle of TinyASR's clip
        middle = (a + b) / 2
        a, b = middle - MAX_SECONDS / 2, middle + MAX_SECONDS / 2
    a, b = math.ceil(a * 1000) / 1000, math.floor(b * 1000) / 1000
    return (a, b) if b - a >= MIN_SECONDS else None


def choose(results, rows, spans, ranges, held_ranges):
    """Errors TinyASR left open, the ones that change meaning first, each with its clip or None (for the person)."""
    rank = lambda pair: RANK.get(router.nfc(pair[1]["severity"]).strip().upper(), 3)
    still_open = sorted(((x, r) for x, r in zip(results, rows) if x["status"] in OPEN), key=rank)
    return [(x, cut(x.get("worst"), spans, ranges, held_ranges)) for x, _ in still_open]


def worst(clips):
    return sum(gem.worst_usd(mk.MODEL, b - a, MAX_OUTPUT) for a, b in clips)


def fetch_job(drive, ticket, folder):
    """scope.json (pinned by the ticket) and every file it pins, checked by router.load_job."""
    data = drive.read(f"{ticket['talk']}_scope.json")
    if sha(data) != ticket["scope_sha256"]:
        raise Block("SAI_SCOPE")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    (folder / "scope.json").write_bytes(data)
    scope, _ = router.read_scope(folder / "scope.json")
    if scope["talk_id"] != ticket["talk"]:
        raise Block("SAI_SCOPE")
    for _, pin in router.pins_of(scope.get("files")):
        path = folder / pin["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(run.drive_get(drive.call, pin.get("drive_id")))
    return router.load_job(folder)


def receipts_of(folder):
    return {p.name: read_json(p) for p in (folder / "receipts").glob("*.json")}


def pack_receipts(folder):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted((folder / "receipts").glob("*.json")):
            z.write(path, "receipts/" + path.name)
    return buffer.getvalue()


def hear(drive, ticket, job, chosen, audio, out, key, gemini):
    """Paid. One clip at a time; receipts are kept per talk, so no job can pay twice or pass the talk's caps.
    Returns (state, reason, new USD, {(a, b): answer})."""
    store, name = out / "talk", f"aon_talk_{job['talk']}.zip"
    run.load_earlier(drive.read(name), store)
    before = sum(r["spent_usd"] for r in receipts_of(store).values())
    budget = min(ticket["max_usd"], mk.MAX_USD_PHIEU, job["scope"]["max_usd"])
    clips = list(dict.fromkeys(c for _, c in chosen if c))[:MAX_CLIPS]
    state, why, answers = "XONG", "" if budget else "SCOPE_MAX_USD_0", {}
    for a, b in clips:
        if drive.stopped():
            state, why = "DUNG", "PHIEU_DUNG"
            break
        old, uploaded = receipts_of(store), []

        def send(model, body, api_key):
            drive.write(name, pack_receipts(store))  # the receipt is on Drive BEFORE the paid call
            uploaded.append(True)
            return gemini(model, body, api_key)

        ident = next(x["id"] for x, c in chosen if c == (a, b))
        got, plan = gem.listen([(ident, {"a": a, "b": b, "raw": "", "asr": ""})], audio, job["audio_sha"], [(a, b)],
                               store / "receipts", budget, MAX_CLIPS, key, send, max_output=MAX_OUTPUT)
        new = [n for n in receipts_of(store) if n not in old]
        if new and not uploaded:  # Drive refused the receipt, so nothing was sent
            for n in new:
                (store / "receipts" / n).unlink()
            raise Block("KHONG_LUU_DUOC_BIEN_NHAN")
        answers[a, b] = got[ident]
        drive.write(name, pack_receipts(store))
        if new and receipts_of(store)[new[0]]["state"] == "STARTED":
            state, why = "HOLD", "MAY_CHU"  # no usable reply: may be billed, never resent
        elif plan["stopped_invalid"]:
            state, why = "HOLD", "CHAT_LUONG"
        elif got[ident]["status"] == "CHUA_GOI_GEMINI":
            why = why or "HET_HAN_MUC"
        if state != "XONG" or why:
            break
    return state, why, sum(r["spent_usd"] for r in receipts_of(store).values()) - before, answers


def work(drive, ticket, out, engine, key, gemini):
    job = fetch_job(drive, ticket, out / "job")
    folder = out / "run"

    def never(*args):
        raise Block("the free pass must not call Gemini")

    run.run_job(out / "job", folder, engine, max_usd=0.0, max_calls=0, call=never)
    data = run.read_stage(folder, "asr", job)
    results = data["results"]
    paid = ticket["lenh"] == "CHAY" and ticket["max_usd"] > 0
    drive.write(f"aon_{drive.job}.zip", run.pack(folder))  # the free results are saved whatever happens next
    held = set(job["scope"]["held_spans"]) | {h["id"] for h in ticket.get("doan_giu", [])}
    spans, unknown, table_error, audio = {}, [], "", job["audio"]
    try:
        if audio is None:
            raise Block("THIEU_AUDIO")
        timed = audio.read_bytes()
        moc = ticket.get("moc")
        if moc:
            table = run.drive_get(drive.call, moc["id"])
            if sha(table) != moc["sha256"] or moc["audio_bytes"] > len(timed):
                raise Block("SAI_BANG_GIO")
            timed = timed[:moc["audio_bytes"]]  # nothing past the timed bytes is ever cut
            audio = out / ("timed" + audio.suffix)
            audio.write_bytes(timed)
        else:
            table = (folder / "moc_thoi_gian.json").read_bytes()
        spans, unknown = read_table(table, job["talk"], timed, held)
    except Block as exc:
        if paid:
            raise
        table_error = str(exc)
    spans = {s: r for s, r in spans.items() if s in job["scope"]["allowed_spans"] and s not in held}
    chosen = choose(results, job["rows"], spans, job["scope"].get("allowed_audio_ranges"),
                    [h["khoang"] for h in ticket.get("doan_giu", []) if "khoang" in h])
    clips = list(dict.fromkeys(c for _, c in chosen if c))
    counts = {"loi_vao": len(results), "khop": sum(x["status"] == "KHOP" for x in results), "con_mo": len(chosen),
              "nghe_duoc": sum(c is not None for _, c in chosen), "so_clip": min(len(clips), MAX_CLIPS),
              "usd_nghe": round(worst(clips[:MAX_CLIPS]), 5), "usd_nghe_tat_ca": round(worst(clips), 5), "da_nghe": 0}
    state, why, usd = "XONG", table_error, 0.0
    if paid:
        if not key:  # without it the call fails after the receipt, and that clip could never be sent again
            raise Block("THIEU_GEMINI_API_KEY")
        state, why, usd, answers = hear(drive, ticket, job, chosen, audio, out, key, gemini)
        for x, clip in chosen:
            got = answers.get(clip)
            if got and got["called_utc"]:
                x.update(heard=got["heard"], usd=got["usd"], called_utc=got["called_utc"])
                counts["da_nghe"] += got["valid"]
        called = {g["called_utc"] for g in answers.values()}  # so tom_tat.json shows the money of these rows
        for n, receipt in receipts_of(out / "talk").items():
            if receipt["called_utc"] in called:
                write_json(folder / "receipts" / n, receipt)
        run.save_stage(folder, "gemini", job, results, timeline=data["timeline"],
                       plan={"calls": len(answers), "worst_usd": worst(answers), "sent": len(answers), "stopped_invalid": False})
        run.stage_report(out / "job", folder)
        drive.write(f"aon_{drive.job}.zip", run.pack(folder))
    counts["cho_nguoi"] = counts["con_mo"] - counts["da_nghe"]
    drive.report(trang_thai=state, ly_do=why, usd=usd, dem=counts, khong_ro=sorted(set(unknown) - held))
    print("Open after TinyASR: %(con_mo)d, can be heard: %(nghe_duoc)d, worst case USD %(usd_nghe).4f for %(so_clip)d clips, "
          "heard by Gemini: %(da_nghe)d." % counts)


def run_phieu(phieu, out, call, engine=None, key=None, gemini=gem.http):
    if not re.fullmatch(mk.PHIEU_ID, phieu):
        raise Block("SAI_MA_PHIEU")
    drive = Drive(call)
    copy = json.loads(drive.read(f"aon_{phieu}.phieu.json"))  # the .gs copy: later edits of the ticket do not count
    ticket = json.loads(copy["phieu"])
    code = mk.validate(ticket, datetime.fromisoformat(copy["nhan_luc_utc"].replace("Z", "+00:00")))
    named = isinstance(ticket, dict) and ticket.get("lenh") == "CHAY" and mk.text(ticket.get("job_id"), mk.JOB)
    drive.job = ticket["job_id"] if named else phieu
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        if not code and (ticket["phieu_id"] != phieu or ticket["lenh"] not in ("CHUAN_BI", "CHAY")):
            code = "SAI_PHIEU"
        if code:
            raise Block(code)
        if drive.stopped():
            drive.report(trang_thai="DUNG", ly_do="PHIEU_DUNG", usd=0)
        else:
            work(drive, ticket, out, engine, key, gemini)
    except Block as exc:
        # A refusal is final. Anything else (network, Drive) leaves no result, so the job can be resumed.
        if str(exc) != "KHONG_LUU_DUOC_BIEN_NHAN":
            drive.report(trang_thai="LOI", usd=0, ly_do=str(exc) if re.fullmatch(r"[A-Z0-9_]+", str(exc)) else "DU_LIEU_SAI")
        raise


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--phieu", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--engine", type=Path, required=True)
    a = p.parse_args(argv)
    try:
        out = audit_out(a.out)
        if out.exists():
            raise Block("output folder already exists; use a new one")
        run_phieu(a.phieu, out, run.drive_session()[0], lambda: tinyasr_check.build_engine(a.engine),
                  os.environ.get("GEMINI_API_KEY"))
        return 0
    except Exception as exc:
        # Logs are public: hand-written reasons only, span numbers hidden, never OS or provider details.
        reason = re.sub(r"P\d{3}", "P***", str(exc)) if isinstance(exc, Block) else type(exc).__name__
        print("BLOCK: " + reason, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
