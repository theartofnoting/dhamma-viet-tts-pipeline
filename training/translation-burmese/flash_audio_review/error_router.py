#!/usr/bin/env python3
"""Scope lock and free, deterministic classification of one talk's error table.

Every stage calls load_job() again: nothing is carried over from memory. The tool
reads drafts and errors, it never changes them and never approves anything.
"""
import csv
import io
import json
import math
from pathlib import Path
import re
import unicodedata

from aon_batch_text_review import Block, ISSUE_TYPES, PIN, load_manifest, sha, stable, valid_spans
from aon_flash_review import sha_file
from draft_rules import MY, RULES

VI_HEADER = ["Đoạn", "Loại", "Mức", "Bản cần sửa", "Chữ hiện tại", "Đề xuất (chưa áp dụng)", "Lý do", "Trạng thái"]
EN_HEADER = ["talk", "span", "type", "severity", "target_lang", "before", "suggested_after", "reason"]
SCOPE_KEYS = {"talk_id", "goal", "allowed_spans", "held_spans", "allowed_audio_ranges", "max_usd", "files"}
AUTOMATIC = {"UNICODE", "MARKDOWN_ESCAPE", "LEAKED_HEADING", "CITATION"}
DOUBTFUL = {"CHƯA RÕ", "UNCERTAIN", "NUMBER_MISSING", "NUMBERS_EN_VI", "CITATION_UNSURE", "CHANT", "ROLE", "POLARITY", "NUMBERS"}
TRANSLATION = set(ISSUE_TYPES) - DOUBTFUL
SAFE_LABELS = set(ISSUE_TYPES) | set(RULES) | DOUBTFUL | {"HIGH", "MEDIUM", "LOW", "CAO", "VỪA", "TRUNG BÌNH", "THẤP"}
HAS_BURMESE = re.compile(f"[{MY}]")
QUOTED = re.compile(f"[{MY}]+(?: +[{MY}]+)*")
NOTE = re.compile(r"\s*\[\s*(P\d{3})\b[^\]]*\]?\s*")
NEXT = {
    "GIU_RIENG": "Ngoài phạm vi: công cụ không mở, không gửi đi đâu. Chủ trang tự giữ.",
    "MAY_TU_SUA": "Chạy clean_drafts.py (miễn phí) trên bản nháp.",
    "NGHE_TINYASR": "Cần nghe lại audio (TinyASR miễn phí).",
    "NGUOI_DUYET": "Chủ trang đọc đề xuất rồi chấp nhận hoặc từ chối.",
    "RA_CHU_GEMINI": "Chưa có đề xuất: dùng quy trình rà chữ hàng loạt sẵn có (BATCH_TEXT_REVIEW.md).",
    "NGUOI_XEM": "Người xem và quyết định.",
}
STATUS = {"GIU_RIENG": "GIU_RIENG", "MAY_TU_SUA": "CHO_MAY_DON", "NGHE_TINYASR": "CHO_NGHE",
          "NGUOI_DUYET": "CHO_DUYET", "RA_CHU_GEMINI": "CHO_RA_CHU", "NGUOI_XEM": "CHO_NGUOI_XEM"}


def nfc(text):
    return unicodedata.normalize("NFC", text or "")


def flat(text):
    return " ".join(nfc(text).casefold().split())


def pins_of(files):
    """(name, pin) for every pinned file in the scope lock."""
    if not isinstance(files, dict) or not {"errors", "manifest"} <= set(files) or set(files) - {"errors", "manifest", "audio", "packets"}:
        raise Block("scope files must list errors, manifest and optionally audio and packets")
    out = []
    for name, value in files.items():
        for pin in value if name in ("manifest", "packets") and isinstance(value, list) else [value]:
            if (not isinstance(pin, dict) or not isinstance(pin.get("path"), str) or not PIN.fullmatch(str(pin.get("sha256", "")))
                    or set(pin) - {"path", "sha256", "drive_id"}):
                raise Block("invalid file pin in scope")
            rel = Path(pin["path"])
            if rel.is_absolute() or ".." in rel.parts or not rel.parts or pin["path"] == "scope.json":
                raise Block("pinned path must stay inside the job folder")
            out.append((name, pin))
    return out


def read_scope(path):
    data = Path(path).read_bytes()
    try:
        scope = json.loads(data.decode("utf-8-sig"))
    except ValueError:
        raise Block("scope.json is not valid JSON") from None
    if not isinstance(scope, dict) or set(scope) - SCOPE_KEYS or not re.fullmatch(r"\d\.\d{3}", str(scope.get("talk_id", ""))):
        raise Block("scope.json has unknown keys or an invalid talk ID")
    allowed = valid_spans(scope.get("allowed_spans"), "allowed_spans")
    held = valid_spans(scope.get("held_spans"), "held_spans")
    if not allowed or set(allowed) & set(held):
        raise Block("empty scope or allowed/held overlap")
    money = scope.get("max_usd")
    if type(money) not in (int, float) or not math.isfinite(money) or money < 0:
        raise Block("scope max_usd must be a number of 0 or more")
    ranges = scope.get("allowed_audio_ranges")
    if held and not ranges:
        raise Block("held spans exist: allowed_audio_ranges is mandatory")
    if ranges is not None:
        if not isinstance(ranges, list) or not ranges:
            raise Block("allowed_audio_ranges must be a list of [start, end] pairs")
        last = 0.0
        for r in ranges:
            if (not isinstance(r, list) or len(r) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in r)
                    or not last <= r[0] < r[1]):
                raise Block("allowed_audio_ranges must be sorted, separate [start, end] pairs in seconds")
            last = r[1]
    return scope, sha(data)


def parse_errors(data, talk_id):
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        header = next(reader, None)
        table = [r for r in reader if r]
    except (UnicodeDecodeError, csv.Error):
        raise Block("error table is not a readable UTF-8 CSV") from None
    if header not in (VI_HEADER, EN_HEADER):
        raise Block("error table has an unknown header")
    rows = []
    for number, cells in enumerate(table, 1):
        if len(cells) != len(header):
            raise Block("error table row has the wrong number of columns")
        if header == VI_HEADER:
            values = [talk_id, *cells[:7]]
        else:
            values = cells
        row = dict(zip(["talk", "span", "type", "severity", "target", "before", "suggested", "reason"], values))
        row["talk"], row["span"] = row["talk"].strip(), row["span"].strip()
        row["id"] = "E" + sha(stable([number, cells]).encode("utf-8"))[:16]
        rows.append(row)
    if len({r["id"] for r in rows}) != len(table):
        raise Block("error count changed while reading")
    return rows


def load_job(job_dir):
    """Read the scope lock and every pinned file again, and check every SHA-256 first."""
    root = Path(job_dir).resolve()
    scope, scope_sha = read_scope(root / "scope.json")
    paths = {}
    for name, pin in pins_of(scope.get("files")):
        path = (root / pin["path"]).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise Block("pinned file is missing or outside the job folder")
        if sha_file(path) != pin["sha256"]:
            raise Block("pinned file SHA256 mismatch")
        paths.setdefault(name, []).append((path, pin["sha256"]))
    texts = {}
    for path, _ in paths["manifest"]:
        manifest, spans = load_manifest(path)
        if manifest["talk_id"] != scope["talk_id"]:
            raise Block("manifest belongs to another talk")
        if set(spans) - set(scope["allowed_spans"]) or set(spans) & set(texts):
            raise Block("manifest holds spans outside the scope or twice")
        texts.update(spans)
    audio = paths.get("audio", [(None, None)])[0]
    return {"scope": scope, "scope_sha": scope_sha, "talk": scope["talk_id"], "texts": texts,
            "rows": parse_errors(paths["errors"][0][0].read_bytes(), scope["talk_id"]),
            "audio": audio[0], "audio_sha": audio[1]}


def evidence(row, raw):
    """Burmese quoted in the error that occurs exactly in this span's RAW."""
    raw, found = nfc(raw), []
    for field in ("before", "reason"):
        for m in QUOTED.finditer(nfc(row[field])):
            for word in [m[0]] if m[0] in raw else m[0].split():
                word = word.strip(" ၊။")
                letters = sum(unicodedata.category(c)[0] in "LM" for c in word)
                if letters >= 4 and word in raw and word not in found:
                    found.append(word)
    return sorted(found, key=len, reverse=True)[:6]


def route(rows, scope, texts):
    """First matching rule wins. Returns the rows with lane, why, next_step and evidence."""
    held = set(scope["held_spans"])
    fields = ("type", "severity", "target", "before", "suggested", "reason")
    secrets = {flat(r[f]) for r in rows if r["span"] in held for f in ("before", "suggested", "reason")}
    secrets = [s for s in secrets if len(s) >= 12]  # short fragments would match everywhere
    out = []
    for row in rows:
        kind = nfc(row["type"]).strip().upper()
        whole = flat(" ".join(row[f] for f in fields))
        note = NOTE.fullmatch(row["before"])
        if row["talk"] != scope["talk_id"] or row["span"] in held or row["span"] not in scope["allowed_spans"]:
            lane, why = "GIU_RIENG", "đoạn hoặc bài nằm ngoài phạm vi"
        elif any(h.casefold() in whole for h in held) or any(s in whole for s in secrets):
            lane, why = "GIU_RIENG", "nội dung nhắc tới đoạn đang giữ riêng"
        elif kind in AUTOMATIC or note and note[1] != row["span"]:
            lane, why = "MAY_TU_SUA", "lỗi xuất file, quy tắc máy dọn được"
        elif kind in DOUBTFUL or HAS_BURMESE.search(row["before"]):
            lane, why = "NGHE_TINYASR", "chính bản Miến gốc còn nghi ngờ"
        elif kind in TRANSLATION and row["suggested"].strip():
            lane, why = "NGUOI_DUYET", "lỗi dịch đã có đề xuất"
        elif kind in TRANSLATION:
            lane, why = "RA_CHU_GEMINI", "lỗi dịch chưa có đề xuất"
        else:
            lane, why = "NGUOI_XEM", "loại lỗi công cụ không biết, không đoán"
        found = evidence(row, texts.get(row["span"], {}).get("RAW", "")) if lane == "NGHE_TINYASR" else []
        out.append(dict(row, lane=lane, why=why, next_step=NEXT[lane], evidence=found))
    return out
