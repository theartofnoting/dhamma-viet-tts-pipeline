#!/usr/bin/env python3
"""Ticket rules, shared by the owner's PC and run_phieu.py. Writes one JSON file; uploads nothing.

  python make_ticket.py chuan-bi --scope 9.999_scope.json --out T.json
  python make_ticket.py chay --scope FILE --job-id NAME --out T.json            free: code and TinyASR only
      paid:      add --max-usd 0.02 --loi "owner's words"
      optional:  --held P032 or P032=100:130    --moc FILE --moc-id DRIVE_ID [--audio FILE --joined FILE]
  python make_ticket.py dung|tiep-tuc --talk 9.999 --job-id NAME --out T.json
"""
import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys

from aon_batch_text_review import Block, audit_out, sha
import error_router as router
import gemini_listen

MODEL, MAX_USD_PHIEU, MAX_USD_THANG = gemini_listen.MODEL, 0.02, 0.30  # the same two caps as in the .gs
PHIEU_ID = r"\d\.\d{3}-\d{8}T\d{6}Z"  # public in the workflow run name: talk number and time only
JOB, HEX64, DRIVE_ID = r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}", r"[0-9a-f]{64}", r"[A-Za-z0-9_-]+"
COMMON = {"v", "phieu_id", "lenh", "talk", "tao_luc_utc"}
FIELDS = {"CHUAN_BI": {"scope_sha256"}, "CHAY": {"job_id", "scope_sha256", "max_usd"},
          "DUNG": {"job_id"}, "TIEP_TUC": {"job_id"}}
OPTIONAL = {"CHAY": {"model", "duyet", "doan_giu", "moc"}}


def num(x):
    return type(x) in (int, float) and math.isfinite(x)


def text(x, pattern):
    return isinstance(x, str) and re.fullmatch(pattern, x, re.ASCII) is not None


def shaped(x, keys):
    return isinstance(x, dict) and set(x) == set(keys)


def held_entry(h):
    if not (isinstance(h, dict) and set(h) in ({"id"}, {"id", "khoang"}) and text(h.get("id"), r"P\d{3}")):
        return False
    r = h.get("khoang", [0, 1])
    return isinstance(r, list) and len(r) == 2 and num(r[0]) and num(r[1]) and 0 <= r[0] < r[1]


def validate(t, now=None):
    """Reason code of the first broken rule, or "". The .gs gives the same codes for the rules it checks."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(t, dict) or t.get("lenh") not in list(FIELDS):
        return "SAI_TRUONG"
    want = COMMON | FIELDS[t["lenh"]]
    if not want <= set(t) or set(t) - want - OPTIONAL.get(t["lenh"], set()):
        return "SAI_TRUONG"
    if not (type(t["v"]) is int and t["v"] == 1 and text(t["phieu_id"], PHIEU_ID) and text(t["talk"], r"\d\.\d{3}")
            and text(t["tao_luc_utc"], r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")):
        return "SAI_KIEU"
    try:
        age = (now - datetime.fromisoformat(t["tao_luc_utc"][:19] + "+00:00")).total_seconds()
    except ValueError:
        return "SAI_KIEU"
    if age > 7 * 86400:
        return "HET_HAN"
    if age < -86400:
        return "TUONG_LAI"
    if "job_id" in t and not (text(t["job_id"], JOB) or t["lenh"] == "DUNG" and t["job_id"] == "*"):
        return "SAI_KIEU"
    if "scope_sha256" in t and not text(t["scope_sha256"], HEX64):
        return "SAI_KIEU"
    if t["lenh"] != "CHAY":
        return ""
    if not (num(t["max_usd"]) and t["max_usd"] >= 0):
        return "SAI_KIEU"
    if "doan_giu" in t and not (isinstance(t["doan_giu"], list) and all(map(held_entry, t["doan_giu"]))):
        return "SAI_KIEU"
    moc = t.get("moc")
    if moc is not None and not (shaped(moc, ("id", "sha256", "audio_bytes")) and text(moc["id"], DRIVE_ID)
                                and text(moc["sha256"], HEX64) and type(moc["audio_bytes"]) is int and moc["audio_bytes"] > 0):
        return "SAI_KIEU"
    if t["max_usd"] > MAX_USD_PHIEU:
        return "VUOT_TRAN_PHIEU"
    if t.get("model", MODEL) != MODEL or t["max_usd"] > 0 and "model" not in t:
        return "SAI_MODEL"
    d = t.get("duyet")
    if t["max_usd"] > 0 and not (shaped(d, ("luc_utc", "loi")) and isinstance(d["luc_utc"], str) and d["luc_utc"]
                                 and isinstance(d["loi"], str) and d["loi"].strip()):
        return "THIEU_DUYET"
    return ""


def run_fields(a, ticket):
    ticket.update(job_id=a.job_id, max_usd=a.max_usd, model=MODEL)
    if a.max_usd > 0:
        ticket["duyet"] = {"luc_utc": ticket["tao_luc_utc"], "loi": a.loi}
    held = []
    for item in a.held:
        match = re.fullmatch(r"(P\d{3})(?:=([0-9.]+):([0-9.]+))?", item)
        if not match:
            raise Block("--held must look like P032 or P032=100:130")
        held.append({"id": match[1], **({"khoang": [float(match[2]), float(match[3])]} if match[2] else {})})
    if held:
        ticket["doan_giu"] = held
    if a.moc:
        if not a.moc_id:
            raise Block("--moc needs --moc-id")
        table = a.moc.read_bytes()
        t = json.loads(table.decode("utf-8-sig"))
        want = t.get("source_audio_sha256_joined") or t.get("audio_sha256")
        timed = (a.joined or a.audio).read_bytes() if a.joined or a.audio else None
        if timed is None or sha(timed) != want or a.audio and not a.audio.read_bytes().startswith(timed):
            raise Block("--moc needs the audio it was timed on: --audio, or --audio with --joined (its first bytes)")
        ticket["moc"] = {"id": a.moc_id, "sha256": sha(table), "audio_bytes": len(timed)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("chuan-bi", "chay", "dung", "tiep-tuc"):
        s = sub.add_parser(name)
        s.add_argument("--out", type=Path, required=True)
        if name in ("chuan-bi", "chay"):
            s.add_argument("--scope", type=Path, required=True)
        else:
            s.add_argument("--talk", required=True)
        if name != "chuan-bi":
            s.add_argument("--job-id", required=True)
        if name == "chay":
            s.add_argument("--max-usd", type=float, default=0.0)
            s.add_argument("--loi", default="")
            s.add_argument("--held", action="append", default=[])
            for flag in ("--moc", "--audio", "--joined"):
                s.add_argument(flag, type=Path)
            s.add_argument("--moc-id")
    a = p.parse_args(argv)
    try:
        out = audit_out(a.out)
        now = datetime.now(timezone.utc)
        ticket = {"v": 1, "lenh": a.cmd.upper().replace("-", "_"), "tao_luc_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
        if a.cmd in ("chuan-bi", "chay"):
            scope, scope_sha = router.read_scope(a.scope)
            ticket.update(talk=scope["talk_id"], scope_sha256=scope_sha)
            if a.cmd == "chay":
                run_fields(a, ticket)
                if a.max_usd > scope["max_usd"]:
                    raise Block("max-usd is above max_usd in scope.json; nothing would be sent")
        else:
            ticket.update(talk=a.talk, job_id=a.job_id)
        ticket["phieu_id"] = f"{ticket['talk']}-{now:%Y%m%dT%H%M%S}Z"
        code = validate(ticket)
        if code:
            raise Block(code)
        with open(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(ticket, f, ensure_ascii=False, indent=1)
        paid = ticket.get("max_usd", 0)
        print(f"Ticket {ticket['phieu_id']}: " + (f"PAID, at most USD {paid}." if paid else "free, no Gemini call.")
              + " Put it in the Drive folder AON_PHIEU_VIEC/PHIEU yourself.")
        return 0
    except Exception as exc:
        print("BLOCK: " + (str(exc) if isinstance(exc, Block) else type(exc).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
