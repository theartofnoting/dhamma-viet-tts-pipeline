"""Shared configuration, security checks, transcript discovery, and sentence-safe text chunking."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "pipeline_config.json"

GMAIL_REGEX = re.compile(r"[A-Za-z0-9._%+-]+@gmail\.com", re.IGNORECASE)
PALI_DIACRITIC_RE = re.compile(r"[āīūṅñṭḍṇḷṃṁĀĪŪṄÑṬḌṆḶṂṀ]")
KNOWN_TAG_INNER_RE = re.compile(
    r"^(?:chuckle|cười|cuoi|sigh|thở dài|tho dai|clear throat|hắng giọng|hang giong|pause\s+[\d.]+\s*(?:ms|s)|nghỉ\s+[\d.]+\s*(?:ms|s))$",
    re.IGNORECASE,
)


def load_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    path = config_path or DEFAULT_CONFIG_PATH
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def resolve_content_repo(explicit: Optional[str] = None) -> Path:
    candidate = explicit or os.environ.get("DHAMMA_CONTENT_REPO", "").strip()
    if candidate:
        return Path(candidate).expanduser().resolve()
    return (REPO_ROOT.parent / "dhamma_content").resolve()


def resolve_cit_src() -> Optional[Path]:
    candidates: List[Path] = []
    env_dir = os.environ.get("CIT_VOICE_STUDIO_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser() / "src")
    candidates.extend(
        [
            REPO_ROOT / ".vendor" / "cit-voice-studio" / "src",
            REPO_ROOT.parent / "cit-voice-studio" / "src",
            Path("/content/cit-voice-studio/src"),
            Path("/tmp/cit-voice-studio/src"),
        ]
    )
    for src_dir in candidates:
        if (src_dir / "vieneu").is_dir() and (src_dir / "vieneu_utils").is_dir():
            resolved = str(src_dir.resolve())
            if resolved not in sys.path:
                sys.path.insert(0, resolved)
            return src_dir.resolve()
    return None


def assert_zero_gmail_leak(text: str, label: str = "content") -> None:
    match = GMAIL_REGEX.search(text)
    if match:
        raise ValueError(f"Zero-Gmail-Leak violation (ADR-009) detected in {label}.")


def discover_talk_transcript(content_repo: Path, talk_id: str, series_folder: str = "Aung Thu Kha") -> Path:
    text_dir = content_repo / "public" / "assets" / "discourses" / "text" / series_folder
    candidates = sorted(text_dir.glob(f"{talk_id}_*_viet.txt"))
    if not candidates:
        raise FileNotFoundError(f"No Vietnamese transcript found for talk '{talk_id}' in {text_dir}")
    return candidates[0]


def _parse_talk_sort_key(talk_id: str) -> tuple[int, int]:
    if "." in talk_id:
        left, right = talk_id.split(".", 1)
        if left.isdigit() and right.isdigit():
            return int(left), int(right)
    if talk_id.isdigit():
        return 3, int(talk_id)
    return 999, 999999


def discover_pending_talks(
    content_repo: Path,
    series_folder: str = "Aung Thu Kha",
    sort_order: str = "series_order",
) -> List[str]:
    """Scan all *_viet.txt transcripts (Folders 01, 02, 04, etc.) and return talks missing Vietnamese audio."""
    text_dir = content_repo / "public" / "assets" / "discourses" / "text" / series_folder
    if not text_dir.is_dir():
        return []

    archive_meta: Dict[str, Any] = {}
    archive_path = content_repo / "public" / "content" / "archive.json"
    if archive_path.is_file():
        archive_data = json.loads(archive_path.read_text(encoding="utf-8"))
        archive_meta = archive_data.get("discourseMeta") or {}

    explicit_state_flags: Dict[str, bool] = {}
    state_files = [
        (content_repo / "training" / "drive_pipeline_state.json", "1"),
        (content_repo / "training" / "drive_folder_02_state.json", "2"),
        (content_repo / "training" / "drive_folder_04_state.json", "4"),
    ]
    for state_path, default_prefix in state_files:
        if not state_path.is_file():
            continue
        data = json.loads(state_path.read_text(encoding="utf-8"))
        folder_code = str(data.get("folderCode") or default_prefix).lstrip("0") or default_prefix
        talks = data.get("talks") or {}
        for _, entry in talks.items():
            if not isinstance(entry, dict):
                continue
            num = str(entry.get("number") or "").strip()
            if not num:
                continue
            tid = f"{folder_code}.{num}" if "." not in num else num
            stages = entry.get("stages") or {}
            if "vietAudio" in stages:
                explicit_state_flags[tid] = bool(stages.get("vietAudio"))

    audio_root = content_repo / "public" / "assets" / "discourses" / "audio" / series_folder
    candidates: List[tuple[str, int]] = []
    for txt_path in sorted(text_dir.glob("*_viet.txt")):
        stem = txt_path.name[: -len("_viet.txt")]
        m = re.match(r"^(\d+\.\d{3}|\d{3})_", txt_path.name)
        if not m:
            continue
        talk_id = m.group(1)
        series_prefix = talk_id.split(".", 1)[0] if "." in talk_id else "3"

        ext_viet = ""
        for meta_key in (
            f"{series_folder}::{series_folder}::{talk_id}",
            f"{series_folder}::Ven. Thantitharra::{talk_id}",
        ):
            meta_entry = archive_meta.get(meta_key)
            if isinstance(meta_entry, dict):
                ext_urls = meta_entry.get("externalAudioUrls") or {}
                if isinstance(ext_urls, dict) and isinstance(ext_urls.get("viet"), str):
                    ext_viet = ext_urls["viet"].strip()
                    if ext_viet:
                        break

        if ext_viet.startswith("https://"):
            continue

        local_audio_dir = audio_root / f"{series_prefix}_viet"
        has_local_audio = any(
            (local_audio_dir / f"{stem}_viet.{ext}").is_file()
            and (local_audio_dir / f"{stem}_viet.{ext}").stat().st_size > 10_000
            for ext in ("mp3", "wav")
        )
        # If state explicitly marks vietAudio=False, any local file is a temporary sample
        if has_local_audio and explicit_state_flags.get(talk_id) is not False:
            continue

        candidates.append((talk_id, txt_path.stat().st_size))

    if sort_order == "shortest_first":
        candidates.sort(key=lambda item: (item[1], *_parse_talk_sort_key(item[0])))
    else:
        candidates.sort(key=lambda item: _parse_talk_sort_key(item[0]))
    return [tid for tid, _ in candidates]


def unwrap_editorial_brackets(line: str) -> str:
    """Remove square brackets around editorial notes while keeping CIT emotion/pause tags."""

    def _repl(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if KNOWN_TAG_INNER_RE.match(inner):
            return match.group(0)
        return inner

    return re.sub(r"\[([^\]]+)\]", _repl, line)


VIET_DIGITS: Dict[str, str] = {
    "0": "không",
    "1": "một",
    "2": "hai",
    "3": "ba",
    "4": "bốn",
    "5": "năm",
    "6": "sáu",
    "7": "bảy",
    "8": "tám",
    "9": "chín",
}

TALK_NUMBER_PREFIXED_RE = re.compile(
    r"(\b(?:Số|Bài|Mã|Mục)\s+)(\d{1,2})\.\s?(\d{3})(?!\d)",
    re.IGNORECASE,
)
TALK_NUMBER_TITLE_HEAD_RE = re.compile(
    r"^(\(?)(\d{1,2})\.\s?(\d{3})(\)?)(?=[.\s:\-–]|$)"
)


def speak_talk_code(series_str: str, item_str: str) -> str:
    """Convert dotted talk ID like ('1', '004') -> 'một chấm không không bốn'."""
    series_num = int(series_str)
    if series_num == 10:
        series_spoken = "mười"
    elif 0 <= series_num <= 9:
        series_spoken = VIET_DIGITS[str(series_num)]
    else:
        series_spoken = " ".join(VIET_DIGITS[d] for d in str(series_num))
    item_spoken = " ".join(VIET_DIGITS[d] for d in item_str)
    return f"{series_spoken} chấm {item_spoken}"


def normalize_talk_numbers_for_tts(line: str, is_title_line: bool = False) -> str:
    """Convert talk identifiers like 'Số 1.001' / '1.004' so TTS never reads them as thousands."""
    normalized = TALK_NUMBER_PREFIXED_RE.sub(
        lambda m: f"{m.group(1)}{speak_talk_code(m.group(2), m.group(3))}",
        line,
    )
    if is_title_line:
        normalized = TALK_NUMBER_TITLE_HEAD_RE.sub(
            lambda m: f"{m.group(1)}{speak_talk_code(m.group(2), m.group(3))}{m.group(4)}",
            normalized,
        )
    return normalized


TIMESTAMP_PREFIX_RE = re.compile(
    r"^\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*(?:Speaker\s+\d+\s*:?\s*)?",
    re.IGNORECASE,
)


def parse_timestamp_to_seconds(timestamp: Optional[str]) -> Optional[float]:
    """Convert MM:SS or H:MM:SS timestamp string into seconds."""
    if not timestamp:
        return None
    parts = [p.strip() for p in timestamp.split(":")]
    if len(parts) == 2 and all(p.isdigit() for p in parts):
        return float(int(parts[0]) * 60 + int(parts[1]))
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        return float(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
    return None


def timestamps_path_for_mp3(mp3_path: Path) -> Path:
    """Return canonical sidecar timestamps path (<stem>_viet.timestamps.json) for an MP3."""
    return mp3_path.with_suffix(".timestamps.json")


def meta_path_for_mp3(mp3_path: Path) -> Path:
    """Return legacy/fallback sidecar metadata path (<stem>_viet.meta.json) for an MP3."""
    return mp3_path.with_suffix(".meta.json")


def extract_vietnamese_paragraph_entries(raw_text: str) -> List[Dict[str, Any]]:
    """Extract normalized paragraphs with their 0-based paragraphIndex and original Burmese [MM:SS] timestamp."""
    entries: List[Dict[str, Any]] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("# "):
            continue
        if re.match(r"^Title\s*\(\s*English\s*\)\s*:", line, re.IGNORECASE):
            continue
        line = re.sub(r"^Title\s*\([^)]+\)\s*:\s*", "", line, flags=re.IGNORECASE)

        original_ts: Optional[str] = None
        ts_match = TIMESTAMP_PREFIX_RE.match(line)
        if ts_match:
            original_ts = ts_match.group(1)
            line = line[ts_match.end() :]

        if not line:
            continue
        line = normalize_talk_numbers_for_tts(line, is_title_line=(len(entries) == 0))
        line = re.sub(r"\*+([^*\n]+)\*+", r"\1", line)
        line = unwrap_editorial_brackets(line)
        line = re.sub(r"\s*[—–]\s*", ", ", line)
        line = re.sub(r"\s*/\s*", ", ", line)
        line = re.sub(
            r"Lành thay!\s*Lành thay!\s*Lành thay!",
            "Lành thay... Lành thay... Lành thay.",
            line,
        )
        line = re.sub(r"[ \t]{2,}", " ", line)
        line = re.sub(r"\s+([,.;:!?])", r"\1", line).strip()
        if line:
            entries.append(
                {
                    "paragraphIndex": len(entries),
                    "originalTimestamp": original_ts,
                    "originalTimestampSec": parse_timestamp_to_seconds(original_ts),
                    "text": line,
                }
            )
    return entries


def extract_vietnamese_paragraphs(raw_text: str) -> List[str]:
    """Normalize raw transcript lines into clean prose paragraphs preserving 100% of text."""
    return [entry["text"] for entry in extract_vietnamese_paragraph_entries(raw_text)]


def _pack_units(units: List[str], max_chars: int) -> List[str]:
    packed: List[str] = []
    current = ""
    for unit in units:
        unit = unit.strip()
        if not unit:
            continue
        if not current:
            current = unit
        elif len(current) + 1 + len(unit) <= max_chars:
            current = f"{current} {unit}"
        else:
            packed.append(current)
            current = unit
    if current:
        packed.append(current)
    return packed


def split_paragraph_for_tts(text: str, max_chars: int = 240) -> List[str]:
    """Split long paragraphs cleanly at sentence/clause boundaries without ever dropping words."""
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]

    sentences = re.split(r"(?:(?<=[.!?…])|(?<=[.!?…][\"”'\)\]]))\s+", clean)
    normalized_units: List[str] = []
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) <= max_chars:
            normalized_units.append(sent)
            continue
        clauses = re.split(r"(?<=[,;:])\s+", sent)
        for clause in clauses:
            clause = clause.strip()
            if not clause:
                continue
            if len(clause) <= max_chars:
                normalized_units.append(clause)
            else:
                words = clause.split(" ")
                w_cur = ""
                for w in words:
                    if not w:
                        continue
                    cand = f"{w_cur} {w}" if w_cur else w
                    if len(cand) <= max_chars:
                        w_cur = cand
                    else:
                        if w_cur:
                            normalized_units.append(w_cur)
                        w_cur = w
                if w_cur:
                    normalized_units.append(w_cur)

    return _pack_units(normalized_units, max_chars=max_chars)


def parse_segment_spec(spec: str, total: int) -> List[int]:
    """Parse comma-separated indices and inclusive ranges like '0,82-88'."""
    indices: List[int] = []
    seen = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            pieces = token.split("-")
            if len(pieces) != 2 or not pieces[0].strip().isdigit() or not pieces[1].strip().isdigit():
                raise ValueError(f"Invalid segment range '{token}' in --segments '{spec}'")
            start = int(pieces[0].strip())
            end = int(pieces[1].strip())
            if start > end:
                raise ValueError(f"Descending segment range '{token}' in --segments '{spec}'")
            for idx in range(start, end + 1):
                if idx < 0 or idx >= total:
                    raise ValueError(f"Segment index {idx} out of range [0, {total - 1}]")
                if idx not in seen:
                    seen.add(idx)
                    indices.append(idx)
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid segment index '{token}' in --segments '{spec}'")
            idx = int(token)
            if idx < 0 or idx >= total:
                raise ValueError(f"Segment index {idx} out of range [0, {total - 1}]")
            if idx not in seen:
                seen.add(idx)
                indices.append(idx)
    if not indices:
        raise ValueError(f"Empty segment selection in --segments '{spec}'")
    return indices
