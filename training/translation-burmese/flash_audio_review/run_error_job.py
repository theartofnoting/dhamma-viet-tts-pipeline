#!/usr/bin/env python3
"""One command for one talk's error table: check scope, route, TinyASR, Gemini if allowed, report.

  python run_error_job.py --job DIR --out NEWDIR [--engine DIR] [--max-usd 0] [--max-calls 0]
  python run_error_job.py --drive-talk 9.999 --out NEWDIR [--engine DIR] [--max-usd 0] [--max-calls 0]
  add --compare 50 to have both engines hear the same clips (the same --out may then be used again)
  add --compare-from RESULT.json to hear, without any Gemini call, the clips AON_Nghe_50_Clip.gs already sent

Prints counts only. All private files stay in --out, outside any Git checkout.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import io
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

from aon_batch_text_review import Block, NoRedirect, audit_out, private_csv, read_json, sha, write_json
from aon_flash_review import probe_duration
import error_router as router
import gemini_listen
import tinyasr_check

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
COLUMNS = ["Mã lỗi", "Đoạn", "Loại", "Mức", "Nhánh xử lý", "Trạng thái", "Nghe từ (phút:giây)", "Nghe đến", "Bản Miến gốc",
           "TinyASR nghe", "Gemini nghe", "Chữ hiện tại", "Đề xuất", "Lý do", "Việc tiếp theo", "Chi phí USD", "Gọi Gemini lúc (UTC)"]
COMPARE = ["Mã clip", "Đoạn", "Từ", "Đến", "Bản Miến gốc", "TinyASR nghe", "Gemini nghe", "Lệch TinyASR–gốc",
           "Lệch Gemini–gốc", "Lệch TinyASR–Gemini", "Trả lời hợp lệ", "Chi phí USD", "Ghi chú"]
TIMES = ["Đoạn", "Câu", "Từ", "Đến", "Từ (giây)", "Đến (giây)", "Cách xác định", "Số điểm neo"]
FILLER, MAX_COMPARE, TO_HEAR = 20.0, 50, 10
LANES = {"NGUOI_DUYET": "Chủ trang duyệt", "NGUOI_XEM": "Người xem", "NGHE_TINYASR": "Chờ nghe lại",
         "RA_CHU_GEMINI": "Chờ rà chữ", "MAY_TU_SUA": "Máy dọn", "GIU_RIENG": "Giữ riêng"}  # owner's work first
STATES = {"GIU_RIENG": "Không xử lý", "CHO_MAY_DON": "Chờ máy dọn", "CHO_NGHE": "Chờ nghe", "CHO_DUYET": "Chờ duyệt",
          "CHO_RA_CHU": "Chờ rà chữ", "CHO_NGUOI_XEM": "Chờ người xem", "WAIT_AUDIO": "Chờ file audio",
          "CHO_TINYASR": "Chờ chạy TinyASR", "KHOP": "TinyASR nghe giống bản Miến, vẫn cần nghe lại",
          "LECH": "TinyASR nghe khác bản Miến", "KHONG_RA_CHU": "TinyASR không ra chữ",
          "CHUA_DINH_VI": "Chưa tìm được chỗ trong audio", "NGUON_CO_VE_DUNG": "Gemini nghe giống bản Miến",
          "NGUON_CO_VE_SAI": "Gemini nghe giống TinyASR, bản Miến có thể sai", "BA_BAN_KHAC_NHAU": "Ba bản khác nhau",
          "HOLD": "Giữ lại: câu trả lời hoặc cuộc gọi Gemini không hợp lệ",
          "HOLD_KHONG_GUI_LAI": "Giữ lại: đã gọi trước đó, không gửi lại"}


def save_stage(out, name, job, results, **extra):
    if [x["id"] for x in results] != [r["id"] for r in job["rows"]]:
        raise Block("error count in differs from count out")
    write_json(out / f"stage_{name}.json", dict(extra, scope_sha256=job["scope_sha"], results=results))


def read_stage(out, name, job):
    data = read_json(out / f"stage_{name}.json")
    if data.get("scope_sha256") != job["scope_sha"]:
        raise Block("scope changed since the previous stage")
    if [x["id"] for x in data["results"]] != [r["id"] for r in job["rows"]]:
        raise Block("error count in differs from count out")
    return data


def audio_ranges(job):
    duration = probe_duration(job["audio"])
    ranges = job["scope"].get("allowed_audio_ranges") or [[0, duration]]
    if ranges[-1][1] > duration + 0.5:
        raise Block("allowed audio range goes past the end of the audio")
    return ranges


def listen_free(job, out, engine):
    """Cut to the allowed ranges first, transcribe, locate. Words are reused only for the same scope."""
    ranges = audio_ranges(job)
    transcribe = engine()
    pcm = [tinyasr_check.decode(job["audio"], a, b) for a, b in ranges]
    cache, tag = out / "asr_words.json", sha((job["scope_sha"] + tinyasr_check.REV).encode())
    saved = read_json(cache) if cache.is_file() else {}
    if saved.get("key") != tag:
        words = [dict(w, start=w["start"] + a, end=w["end"] + a) for (a, _), piece in zip(ranges, pcm) for w in transcribe(piece)]
        saved = {"key": tag, "words": words}
        write_json(cache, saved)
    raws = {s: job["texts"][s]["RAW"] for s in sorted(job["texts"]) if "RAW" in job["texts"][s]}
    return ranges, pcm, transcribe, tinyasr_check.locate(raws, saved["words"])


def stage_route(job_dir, out):
    job = router.load_job(job_dir)
    routed = router.route(job["rows"], job["scope"], job["texts"])
    save_stage(out, "route", job, [{"id": r["id"], "lane": r["lane"], "status": router.STATUS[r["lane"]], "why": r["why"],
                                    "next_step": r["next_step"], "evidence": r["evidence"]} for r in routed])


def stage_asr(job_dir, out, engine):
    """Returns what compare mode needs to hear more clips, or None without audio or engine."""
    job = router.load_job(job_dir)
    results = read_stage(out, "route", job)["results"]
    todo = [(x, r) for x, r in zip(results, job["rows"]) if x["lane"] == "NGHE_TINYASR"]
    heard, times = None, {}
    if job["audio"] is None:
        for x, _ in todo:
            x.update(status="WAIT_AUDIO", next_step="Thêm file audio vào scope.json rồi chạy lại.")
    elif engine is None:
        for x, _ in todo:
            x.update(status="CHO_TINYASR", next_step="Chạy lại có TinyASR (--engine).")
    else:
        heard = listen_free(job, out, engine)
        ranges, pcm, transcribe, located = heard
        for x, row in todo:
            x.update(tinyasr_check.judge(dict(row, evidence=x["evidence"]), located, ranges, pcm, transcribe))
            x.update(lane="NGUOI_XEM", next_step="Nghe đoạn audio theo mốc giờ rồi quyết định." if x["start"] is not None
                     else "Không định vị được: người nghe lại cả đoạn này.")
        times = tinyasr_check.timeline(located, ranges)
    save_stage(out, "asr", job, results, timeline=times)
    return heard


def apply_gemini(x, g):
    x.update(heard=g["heard"], usd=g["usd"], called_utc=g["called_utc"])
    if g["status"] != "CHUA_GOI_GEMINI" and x["status"] in ("LECH", "KHONG_RA_CHU"):
        x["status"] = g["status"]


def money_line(plan, budget, max_calls):
    print(f"Gemini: {plan['calls']} new calls planned, worst case USD {plan['worst_usd']:.4f}, "
          f"budget USD {budget:.4f}, call cap {max_calls}, sent {plan['sent']}.")


def stage_gemini(job_dir, out, max_usd, max_calls, key, call=gemini_listen.http, model=gemini_listen.MODEL):
    job = router.load_job(job_dir)
    data = read_stage(out, "asr", job)
    results = data["results"]
    todo = [(x["id"], x["worst"]) for x in results if x["status"] in ("LECH", "KHONG_RA_CHU")]
    budget = min(max_usd, job["scope"]["max_usd"])
    (out / "receipts").mkdir(parents=True, exist_ok=True)
    plan = {"calls": 0, "worst_usd": 0.0, "sent": 0, "stopped_invalid": False}
    if todo:
        heard, plan = gemini_listen.listen(todo, job["audio"], job["audio_sha"], audio_ranges(job), out / "receipts",
                                           budget, max_calls, key, call, model)
        for x in results:
            if x["id"] in heard:
                apply_gemini(x, heard[x["id"]])
    save_stage(out, "gemini", job, results, plan=plan, timeline=data["timeline"])
    money_line(plan, budget, max_calls)


def choose_clips(results, heard, number):
    """Clips of routed errors first, then evenly spaced 20 s clips inside located allowed spans."""
    ranges, pcm, transcribe, located = heard
    chosen, seen = [], set()
    for x in results:
        for i, clip in enumerate(x.get("clips", []), 1):
            if (clip["a"], clip["b"]) not in seen:
                seen.add((clip["a"], clip["b"]))
                chosen.append(dict(clip, id=x["id"] if i == 1 else f"{x['id']}.{i}"))
    chosen = chosen[:number]
    windows = []
    for sid, span in located["spans"].items():
        if span == "NOT_LOCATED":
            continue
        for a, b in ranges:
            t, end = math.ceil(max(a, span["start"]) * 1000) / 1000, math.floor(min(b, span["end"]) * 1000) / 1000
            while end - t >= 5:
                stop = min(round(t + FILLER, 3), end)
                if not any(c["a"] < stop and t < c["b"] for c in chosen):
                    windows.append((t, stop, sid))
                t = stop
    windows.sort()
    want = min(number - len(chosen), len(windows))
    for i in range(want):
        a, b, sid = windows[i * len(windows) // want]
        chosen.append(dict(tinyasr_check.hear(a, b, sid, located, ranges, pcm, transcribe), id=f"C{i + 1:03d}"))
    return chosen


def stage_compare(job_dir, out, heard, number, max_usd, max_calls, key, call=gemini_listen.http):
    """Both engines on the same clips. The list is written before any call; no winner is named."""
    job = router.load_job(job_dir)
    data = read_stage(out, "asr", job)
    results = data["results"]
    if heard is None:
        raise Block("compare needs the audio and --engine")
    ranges = heard[0]
    listed = out / "compare_clips.json"
    saved = read_json(listed) if listed.is_file() else {}
    if saved.get("scope_sha256") != job["scope_sha"] or saved.get("number") != number:
        saved = {"scope_sha256": job["scope_sha"], "number": number, "clips": choose_clips(results, heard, number)}
        write_json(listed, saved)
    clips = saved["clips"]
    if any(c["span"] not in job["texts"] or c["span"] in job["scope"]["held_spans"] for c in clips):
        raise Block("clip list holds a span outside the scope")
    budget = min(max_usd, job["scope"]["max_usd"])
    (out / "receipts").mkdir(parents=True, exist_ok=True)
    answers, plan = gemini_listen.listen([(c["id"], c) for c in clips], job["audio"], job["audio_sha"], ranges,
                                         out / "receipts", budget, max_calls, key, call)
    for c in clips:
        for x in results:
            if x.get("worst") and (x["worst"]["a"], x["worst"]["b"]) == (c["a"], c["b"]):
                apply_gemini(x, answers[c["id"]])
    receipts = [read_json(p) for p in (out / "receipts").glob("*.json")]
    write_comparison(job, out, clips, answers, {
        "invalid_answers": sum(r["state"] == "HOLD" for r in receipts),
        "actual_usd_from_usage": sum(r["spent_usd"] for r in receipts if r["usage_known"]),
        "calls_without_usage": sum(not r["usage_known"] for r in receipts)},
        [r["seconds"] for r in receipts if "seconds" in r])
    save_stage(out, "gemini", job, results, plan=plan, timeline=data["timeline"])
    money_line(plan, budget, max_calls)


def write_comparison(job, out, clips, answers, extra, gemini_seconds):
    """so_sanh.csv and compare_summary.json: agreement between texts, never a winner."""
    rows, gaps = [], {"tinyasr_goc": [], "gemini_goc": [], "tinyasr_gemini": []}
    for c in clips:
        g = answers[c["id"]]
        raw, asr, gem = (tinyasr_check.norm(t)[0] for t in (c["raw"], c["asr"], g["heard"]))
        values = {"tinyasr_goc": tinyasr_check.distance(asr, raw)} if raw else {}
        if g["valid"]:
            values["tinyasr_gemini"] = tinyasr_check.distance(asr, gem)
            if raw:
                values["gemini_goc"] = tinyasr_check.distance(gem, raw)
        for name, value in values.items():
            gaps[name].append(value)
        shown = [f"{values[n]:.3f}" if n in values else "" for n in gaps]
        valid = "có" if g["valid"] else "chưa gọi" if g["status"] == "CHUA_GOI_GEMINI" else "không"
        rows.append((values.get("tinyasr_gemini", -1.0), dict(zip(COMPARE, [
            c["id"], c["span"], clock(c["a"]), clock(c["b"]), c["raw"], c["asr"], g["heard"], *shown, valid, f"{g['usd']:.6f}", ""]))))
    rows.sort(key=lambda r: -r[0])
    for score, row in rows[:TO_HEAR]:
        if score >= 0:
            row["Ghi chú"] = "Cần người nghe"
    private_csv(out / "so_sanh.csv", COMPARE, [row for _, row in rows])
    times = {"tinyasr": [c["asr_sec"] for c in clips], "gemini": gemini_seconds}
    summary = dict(extra, clips=len(clips), median_distance={n: median(v) if v else None for n, v in gaps.items()},
                   median_seconds_per_clip={n: median(v) if v else None for n, v in times.items()})
    write_json(out / "compare_summary.json", dict(summary, scope_sha256=job["scope_sha"]))
    print(f"Compare: {len(clips)} clips.")


def stage_from(job_dir, out, heard, source):
    """The clips Apps Script already sent to Gemini, heard by TinyASR by the same bytes. No Gemini call."""
    job = router.load_job(job_dir)
    data = read_stage(out, "asr", job)
    if heard is None:
        raise Block("compare needs the audio and --engine")
    ranges, _, transcribe, located = heard
    done, audio = read_json(source), job["audio"].read_bytes()
    if done["config"]["TALK"] != job["talk"] or done["parts"][-1]["b1"] != len(audio) or any(
            sha(audio[p["b0"]:p["b1"]]) != p["sha256"] for p in done["parts"]):
        raise Block("the audio is not the joined parts of that Apps Script run")
    clips, answers, outside = [], {}, 0
    for c in done["clips"]:
        a, b, piece = c["t0"], c["t1"], audio[c["b0"]:c["b1"]]
        if c.get("sha256") and sha(piece) != c["sha256"]:
            raise Block("clip bytes differ from what was sent")
        if not any(x <= a < b <= y for x, y in ranges):
            outside += 1
            continue
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clip.mp3"
            path.write_bytes(piece)
            pcm = tinyasr_check.decode(path, 0, b - a + 1)
        began = time.monotonic()
        asr = " ".join(w["text"] for w in transcribe(pcm, open_vad=True))
        seconds = time.monotonic() - began
        spans, raw = [], []
        for sid, span in located["spans"].items():
            if span != "NOT_LOCATED" and span["start"] < b and a < span["end"]:
                spans.append(sid)
                raw.append(tinyasr_check.raw_window(located, sid, a, b)[1])
        clips.append({"id": c["id"], "span": "+".join(spans), "a": a, "b": b, "raw": " ".join(raw), "asr": asr, "asr_sec": seconds})
        valid = c["status"] == "COMPLETE"
        answers[c["id"]] = {"heard": c.get("heard", "") if valid else "", "valid": valid, "usd": c.get("usd", 0.0),
                            "status": "" if c["status"] else "CHUA_GOI_GEMINI"}
    sent = [c for c in done["clips"] if c["status"]]
    write_comparison(job, out, clips, answers, {
        "clips_outside_scope": outside, "invalid_answers": sum(c["status"] == "HOLD" for c in sent),
        "actual_usd_from_usage": sum(c["usd"] for c in sent if "tokens" in c),
        "calls_without_usage": sum("tokens" not in c for c in sent)}, [c["seconds"] for c in sent if "seconds" in c])
    save_stage(out, "gemini", job, data["results"], plan={"calls": 0, "worst_usd": 0.0, "sent": 0, "stopped_invalid": False},
               timeline=data["timeline"])


def clock(seconds):
    return "" if seconds is None else "%d:%02d" % divmod(int(seconds), 60)


def stamp(seconds):
    """MM:SS or H:MM:SS, the form pipeline/common.py reads."""
    if seconds is None:
        return ""
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def write_timeline(out, job, times):
    """Every allowed span once; held spans once, without time or text."""
    held = set(job["scope"]["held_spans"])
    segments, table = [], []
    for sid in sorted(set(job["scope"]["allowed_spans"]) | held):
        unit = times.get(sid) or dict(tinyasr_check.blank_unit(), sentences=[])
        if sid in held:
            unit = dict(tinyasr_check.blank_unit("GIU_RIENG"), sentences=[])
        start = unit["startSec"]
        segments.append(dict(unit, span=sid, originalTimestamp=stamp(start) or None,
                             originalTimestampSec=None if start is None else int(start)))
        for number, u in [("", unit), *((s["index"], s) for s in unit["sentences"])]:
            table.append(dict(zip(TIMES, [sid, number, stamp(u["startSec"]), stamp(u["endSec"]),
                                          "" if u["startSec"] is None else u["startSec"], "" if u["endSec"] is None else u["endSec"],
                                          u["method"], u["anchors"]])))
    write_json(out / "moc_thoi_gian.json", {
        "talk_id": job["talk"], "audio_sha256": job["audio_sha"], "scope_sha256": job["scope_sha"],
        "tool_versions": {"error_job": "1.0", "tinyasr_rev": tinyasr_check.REV},
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "human_verified": False, "segments": segments})
    private_csv(out / "moc_thoi_gian.csv", TIMES, table)


def stage_report(job_dir, out):
    job = router.load_job(job_dir)
    data = read_stage(out, "gemini", job)
    table = []
    for x, row in zip(data["results"], job["rows"]):
        private = x["lane"] == "GIU_RIENG"
        label = lambda v: v if not private or v.strip().upper() in router.SAFE_LABELS else ""
        clip = x.get("worst") or (x.get("clips") or [{}])[0]
        table.append(dict(zip(COLUMNS, [
            x["id"], row["span"] if re.fullmatch(r"P\d{3}", row["span"]) else "", label(row["type"]), label(row["severity"]),
            f"{LANES[x['lane']]} ({x['lane']})", f"{STATES[x['status']]} ({x['status']})", clock(x.get("start")), clock(x.get("end")),
            "" if private else clip.get("raw") or " | ".join(x.get("evidence", [])),
            "" if private else clip.get("asr", ""), "" if private else x.get("heard", ""),
            "" if private else row["before"], "" if private else row["suggested"], "" if private else row["reason"],
            x["next_step"], f"{x['usd']:.6f}" if x.get("usd") else "0", x.get("called_utc", "")])))
    order = list(LANES)
    ranked = sorted(zip(data["results"], table), key=lambda p: order.index(p[0]["lane"]))
    private_csv(out / "bang_viec.csv", COLUMNS, [row for _, row in ranked])
    write_timeline(out, job, data["timeline"])
    receipts = [read_json(p) for p in (out / "receipts").glob("*.json")]
    summary = {"talk_id": job["talk"], "scope_sha256": job["scope_sha"], "errors_in": len(job["rows"]), "errors_out": len(table),
               "lanes": dict(Counter(x["lane"] for x in data["results"])),
               "statuses": dict(Counter(x["status"] for x in data["results"])), "gemini": data["plan"],
               "reserved_usd": sum(r["reserved_usd"] for r in receipts), "spent_usd": sum(r["spent_usd"] for r in receipts)}
    compared = out / "compare_summary.json"
    if compared.is_file() and read_json(compared)["scope_sha256"] == job["scope_sha"]:
        summary["compare"] = read_json(compared)
    write_json(out / "tom_tat.json", summary)
    print("Errors in %d, out %d." % (summary["errors_in"], summary["errors_out"]), "Lanes:", json.dumps(summary["lanes"], sort_keys=True))
    return summary


def run_job(job_dir, out, engine=None, max_usd=0.0, max_calls=0, key=None, call=gemini_listen.http, compare=0,
            after=lambda: None, compare_from=None):
    """Free lanes first. `after` is called when each stage is done."""
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    stage_route(job_dir, out)
    after()
    heard = stage_asr(job_dir, out, engine)
    after()
    if compare_from:
        stage_from(job_dir, out, heard, compare_from)
    elif compare:
        stage_compare(job_dir, out, heard, compare, max_usd, max_calls, key, call)
    else:
        stage_gemini(job_dir, out, max_usd, max_calls, key, call)
    after()
    summary = stage_report(job_dir, out)
    after()
    return summary


def drive_session():
    """(call(method, url, body, content_type) -> bytes, may_create). Service account, else the user's own login."""
    secret = os.environ.get("AON_DRIVE_SA_JSON")
    import google.auth
    from google.auth.transport.requests import Request
    scopes = ["https://www.googleapis.com/auth/drive"]
    if secret:
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(json.loads(secret), scopes=scopes)
    else:
        creds = google.auth.default(scopes=scopes)[0]

    def call(method, url, body=None, content_type="application/zip"):
        if not creds.valid:
            creds.refresh(Request())
        headers = {"Authorization": "Bearer " + creds.token}
        if body is not None:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=600) as res:
            return res.read()

    return call, not secret


def drive_search(call, name):
    query = urllib.parse.urlencode({"q": f"name = '{name}' and trashed = false", "fields": "nextPageToken,files(id)",
                                    "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
    reply = json.loads(call("GET", API + "?" + query))
    return [f["id"] for f in reply.get("files", [])] + (["more"] if reply.get("nextPageToken") else [])


def drive_get(call, file_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", str(file_id)):
        raise Block("invalid or missing drive_id in scope")
    return call("GET", f"{API}/{file_id}?alt=media&supportsAllDrives=true")


def drive_create_zip(call, name, scope_id):
    """Only with the user's own login: an empty result zip beside the scope file."""
    parents = json.loads(call("GET", f"{API}/{scope_id}?fields=parents&supportsAllDrives=true")).get("parents", [])
    empty = io.BytesIO()
    zipfile.ZipFile(empty, "w").close()
    meta = json.dumps({"name": name, "parents": parents[:1]}).encode()
    body = (b"--aon\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n" + meta
            + b"\r\n--aon\r\nContent-Type: application/zip\r\n\r\n" + empty.getvalue() + b"\r\n--aon--\r\n")
    reply = call("POST", UPLOAD + "?uploadType=multipart&supportsAllDrives=true", body, "multipart/related; boundary=aon")
    return json.loads(reply)["id"]


KEPT = r"receipts/[0-9a-f]{64}\.json|compare_clips\.json|compare_summary\.json|so_sanh\.csv"


def load_earlier(data, out):
    """Receipts and the clip list of earlier runs, by fixed names only."""
    (out / "receipts").mkdir(parents=True, exist_ok=True)
    if not data:
        return
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                if re.fullmatch(KEPT, name):
                    (out / name).write_bytes(z.read(name))
    except zipfile.BadZipFile:
        raise Block("result zip is damaged; earlier receipts cannot be read") from None


def pack(out):
    buffer = io.BytesIO()
    names = ["bang_viec.csv", "tom_tat.json", "moc_thoi_gian.json", "moc_thoi_gian.csv", "so_sanh.csv",
             "compare_clips.json", "compare_summary.json"]
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for path in [*(out / n for n in names), *sorted((out / "receipts").glob("*.json"))]:
            if path.is_file():
                z.write(path, path.relative_to(out).as_posix())
    return buffer.getvalue()


def run_drive(talk, out, call, may_create=False, engine=None, max_usd=0.0, max_calls=0, key=None,
              gemini=gemini_listen.http, compare=0):
    """A service account never creates a Drive file: it only updates the existing <talk>_ket_qua.zip."""
    if not re.fullmatch(r"\d\.\d{3}", talk):
        raise Block("invalid talk ID")
    scopes = drive_search(call, f"{talk}_scope.json")
    results = drive_search(call, f"{talk}_ket_qua.zip")
    if len(scopes) != 1 or len(results) > 1 or not results and not may_create:
        raise Block("Drive must hold exactly one scope file and one result zip for this talk")
    result_id = results[0] if results else drive_create_zip(call, f"{talk}_ket_qua.zip", scopes[0])
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    load_earlier(drive_get(call, result_id), out)
    job = out / "job"
    job.mkdir(mode=0o700, exist_ok=True)
    (job / "scope.json").write_bytes(drive_get(call, scopes[0]))
    scope, _ = router.read_scope(job / "scope.json")
    if scope["talk_id"] != talk:
        raise Block("scope file belongs to another talk")
    for _, pin in router.pins_of(scope.get("files")):
        path = job / pin["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(drive_get(call, pin.get("drive_id")))
    router.load_job(job)
    save = lambda: call("PATCH", f"{UPLOAD}/{result_id}?uploadType=media&supportsAllDrives=true", pack(out))
    try:
        return run_job(job, out, engine, max_usd, max_calls, key, gemini, compare, after=save)
    finally:
        save()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--job", type=Path)
    source.add_argument("--drive-talk")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--engine", type=Path)
    p.add_argument("--max-usd", type=float, default=0.0)
    p.add_argument("--max-calls", type=int, default=0)
    p.add_argument("--compare", type=int, default=0)
    p.add_argument("--compare-from", type=Path)
    a = p.parse_args(argv)
    try:
        if not math.isfinite(a.max_usd) or a.max_usd < 0 or a.max_calls < 0 or not 0 <= a.compare <= MAX_COMPARE:
            raise Block("max-usd and max-calls must be 0 or more; compare at most 50")
        if a.compare_from and (a.compare or not a.job):
            raise Block("--compare-from works with --job only, without --compare")
        out = audit_out(a.out)
        if out.exists() and not a.compare:
            raise Block("output folder already exists; use a new one")
        engine = (lambda: tinyasr_check.build_engine(a.engine)) if a.engine else None
        key = os.environ.get("GEMINI_API_KEY")
        if a.job:
            run_job(a.job, out, engine, a.max_usd, a.max_calls, key, compare=a.compare, compare_from=a.compare_from)
        else:
            call, may_create = drive_session()
            run_drive(a.drive_talk, out, call, may_create, engine, a.max_usd, a.max_calls, key, compare=a.compare)
        return 0
    except Exception as exc:
        # Logs may be public: hand-written Block reasons only, span numbers hidden, never OS or provider details.
        reason = re.sub(r"P\d{3}", "P***", str(exc)) if isinstance(exc, Block) else type(exc).__name__
        print("BLOCK: " + reason, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
