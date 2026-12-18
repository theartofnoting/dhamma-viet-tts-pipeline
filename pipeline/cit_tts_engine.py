"""Production CIT Voice Studio TTS engine with SHA-256 chunk caching, acoustic QA, and lossless stitching."""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .common import (
    PALI_DIACRITIC_RE,
    REPO_ROOT,
    TALK_NUMBER_PREFIXED_RE,
    assert_zero_gmail_leak,
    discover_pending_talks,
    discover_talk_transcript,
    extract_vietnamese_paragraph_entries,
    load_config,
    parse_segment_spec,
    resolve_cit_src,
    resolve_content_repo,
    split_paragraph_for_tts,
    timestamps_path_for_mp3,
)
from .qa_audio import audit_mp3_deliverable, is_subset_sidecar, load_audio_sidecar

DEFAULT_DICT_PATH = REPO_ROOT / "dictionaries" / "pali_viet_tts_dictionary.csv"


def _try_import_numpy():
    try:
        import numpy as np

        return np
    except ModuleNotFoundError:
        return None


def _try_import_soundfile():
    try:
        import soundfile as sf

        return sf
    except ModuleNotFoundError:
        return None


def _to_float32_1d(wav):
    np = _try_import_numpy()
    if np is not None:
        return np.asarray(wav, dtype=np.float32).reshape(-1)
    if isinstance(wav, array.array) and wav.typecode == "f":
        return wav
    return array.array("f", (float(x) for x in wav))


def _wav_len(wav) -> int:
    return int(wav.size) if hasattr(wav, "size") else len(wav)


def _zeros_wav(n_samples: int):
    np = _try_import_numpy()
    if np is not None:
        return np.zeros(n_samples, dtype=np.float32)
    return array.array("f", [0.0] * n_samples)


def _concat_wavs(parts: List[Any]):
    np = _try_import_numpy()
    if np is not None:
        return np.concatenate(parts) if parts else np.array([], dtype=np.float32)
    out = array.array("f")
    for part in parts:
        out.extend(part)
    return out


def _read_wav(path: Path) -> Tuple[Any, int]:
    sf = _try_import_soundfile()
    if sf is not None:
        return sf.read(str(path), dtype="float32")
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(n_frames)
    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width {sampwidth} in fallback reader for {path}")
    total_samples = n_frames * n_channels
    ints = struct.unpack(f"<{total_samples}h", raw)
    if n_channels > 1:
        ints = ints[::n_channels]
    return array.array("f", (s / 32768.0 for s in ints)), sr


def _write_wav_pcm16(path: Path, wav: Any, sr: int) -> None:
    sf = _try_import_soundfile()
    if sf is not None:
        sf.write(str(path), wav, sr, format="WAV", subtype="PCM_16")
        return
    arr = _to_float32_1d(wav)
    clamped = [max(-32768, min(32767, int(round(s * 32767.0)))) for s in arr]
    raw = struct.pack(f"<{len(clamped)}h", *clamped) if clamped else b""
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(raw)


def load_pronunciation_dict(csv_path: Path):
    resolve_cit_src()
    from vieneu_utils.pronunciation import PronunciationDict, validate_entries

    raw_entries = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            word = (row.get("Từ gốc") or "").strip()
            reading = (row.get("Cách đọc") or "").strip()
            raw_case = (row.get("Phân biệt hoa thường") or "không").strip().lower()
            if not word or not reading:
                continue
            raw_entries.append(
                {
                    "word": word,
                    "reading": reading,
                    "match_case": raw_case in ("có", "co", "true", "1", "yes"),
                }
            )
    return PronunciationDict(validate_entries(raw_entries))


def chunk_cache_key(mode: str, backend: str, precision: str, voice: str, text: str) -> str:
    payload = "|".join(["v1", mode, backend, precision, voice, text]).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def compute_synthesis_content_hash(
    applied_paragraphs: List[str],
    voice: str,
    mode: str,
    precision: str,
    bitrate: str,
    segments_spec: Optional[str] = None,
    max_segments: Optional[int] = None,
) -> str:
    """Compute full SHA-256 fingerprint of spoken text and synthesis settings."""
    payload = {
        "version": 1,
        "applied_paragraphs": applied_paragraphs,
        "voice": voice,
        "mode": mode,
        "precision": precision,
        "bitrate": bitrate,
        "segments_spec": segments_spec,
        "max_segments": max_segments,
    }
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def prepare_talk_plan(
    raw_text: str,
    pdict,
    max_chunk_chars: int = 240,
    segments_spec: Optional[str] = None,
    max_segments: Optional[int] = None,
) -> Tuple[List[List[str]], List[str], List[Dict[str, Any]], int]:
    """Prepare paragraphs -> chunks with original Burmese timestamp metadata and full paragraph count."""
    all_entries = extract_vietnamese_paragraph_entries(raw_text)
    total_source_paragraphs = len(all_entries)
    selected_entries = all_entries
    if segments_spec is not None:
        selected = parse_segment_spec(segments_spec, total_source_paragraphs)
        selected_entries = [all_entries[i] for i in selected]
    elif max_segments is not None:
        selected_entries = all_entries[:max_segments]

    applied_paragraphs: List[str] = []
    chunk_groups: List[List[str]] = []
    paragraph_metas: List[Dict[str, Any]] = []
    for entry in selected_entries:
        spoken = pdict.apply(entry["text"])
        spoken = re.sub(r"[ \t]{2,}", " ", spoken)
        spoken = re.sub(r"\s+([,.;:!?])", r"\1", spoken).strip()
        if not spoken:
            continue
        chunks = split_paragraph_for_tts(spoken, max_chars=max_chunk_chars)
        if not chunks:
            continue
        applied_paragraphs.append(spoken)
        chunk_groups.append(chunks)
        paragraph_metas.append(
            {
                "paragraphIndex": entry["paragraphIndex"],
                "originalTimestamp": entry["originalTimestamp"],
                "originalTimestampSec": entry["originalTimestampSec"],
            }
        )

    return chunk_groups, applied_paragraphs, paragraph_metas, total_source_paragraphs


def prepare_talk_chunks(
    raw_text: str,
    pdict,
    max_chunk_chars: int = 240,
    segments_spec: Optional[str] = None,
    max_segments: Optional[int] = None,
) -> Tuple[List[List[str]], List[str]]:
    """Prepare paragraphs -> chunks without dropping words, applying PronunciationDict per paragraph."""
    chunk_groups, applied_paragraphs, _, _ = prepare_talk_plan(
        raw_text=raw_text,
        pdict=pdict,
        max_chunk_chars=max_chunk_chars,
        segments_spec=segments_spec,
        max_segments=max_segments,
    )
    return chunk_groups, applied_paragraphs


def validate_prepared_paragraphs(paragraphs: List[str]) -> Tuple[int, List[str]]:
    from sea_g2p import Normalizer

    norm = Normalizer(lang="vi")
    leftover_pali = 0
    en_spans: List[str] = []
    for para in paragraphs:
        if PALI_DIACRITIC_RE.search(para):
            leftover_pali += 1
        normed = norm.normalize(para, punc_norm=True)
        for match in re.findall(r"<en>.*?</en>", normed):
            en_spans.append(match)
    return leftover_pali, en_spans


_SUSPICIOUS_TTS_TOKEN_RE = re.compile(
    r"(?i)(?<!\w)(?:sayadaw\w*|sa\s+ya\s+đo\w*|ya)(?!\w)"
)


def audit_pronunciation_paragraphs(paragraphs: List[str]) -> Dict[str, Any]:
    """Audit spoken paragraphs for leftover Pali, unconverted X.YYY numbers, <en> spans, and suspicious syllables."""
    leftover_pali = 0
    unconverted_talk_numbers: List[str] = []
    suspicious_tokens: List[str] = []
    seen_suspicious: set[str] = set()
    en_spans: List[str] = []

    norm = None
    try:
        from sea_g2p import Normalizer

        norm = Normalizer(lang="vi")
    except ModuleNotFoundError:
        norm = None

    for para in paragraphs:
        if PALI_DIACRITIC_RE.search(para):
            leftover_pali += 1
        for num_match in TALK_NUMBER_PREFIXED_RE.finditer(para):
            unconverted_talk_numbers.append(num_match.group(0).strip())
        for tok_match in _SUSPICIOUS_TTS_TOKEN_RE.finditer(para):
            tok = tok_match.group(0).strip()
            low = tok.lower()
            if low not in seen_suspicious and len(suspicious_tokens) < 10:
                seen_suspicious.add(low)
                suspicious_tokens.append(tok)
        if norm is not None:
            normed = norm.normalize(para, punc_norm=True)
            for match in re.findall(r"<en>.*?</en>", normed):
                en_spans.append(match)

    title_preview = paragraphs[0][:140] if paragraphs else ""
    return {
        "leftover_pali": leftover_pali,
        "unconverted_talk_numbers": unconverted_talk_numbers,
        "en_spans": en_spans,
        "suspicious_tokens": suspicious_tokens,
        "title_preview": title_preview,
    }


def trim_and_fade_audio(
    wav,
    sr: int,
    threshold: float = 0.0005,
    keep_pad_ms: int = 80,
    fade_ms: int = 6,
):
    np = _try_import_numpy()
    if np is not None:
        arr = np.asarray(wav, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return arr
        nonzero = np.flatnonzero(np.abs(arr) > threshold)
        if nonzero.size == 0:
            return np.array([], dtype=np.float32)

        pad = int(sr * keep_pad_ms / 1000)
        start = max(0, int(nonzero[0]) - pad)
        end = min(arr.size, int(nonzero[-1]) + pad + 1)
        trimmed = arr[start:end].copy()

        fade_samples = min(trimmed.size // 2, int(sr * fade_ms / 1000))
        if fade_samples > 0:
            ramp = np.linspace(0.0, 1.0, fade_samples, dtype=np.float32)
            trimmed[:fade_samples] *= ramp
            trimmed[-fade_samples:] *= ramp[::-1]
        return trimmed

    arr = _to_float32_1d(wav)
    n = len(arr)
    if n == 0:
        return arr
    first = -1
    last = -1
    for i, s in enumerate(arr):
        if abs(s) > threshold:
            if first < 0:
                first = i
            last = i
    if first < 0:
        return array.array("f")

    pad = int(sr * keep_pad_ms / 1000)
    start = max(0, first - pad)
    end = min(n, last + pad + 1)
    trimmed = array.array("f", arr[start:end])

    fade_samples = min(len(trimmed) // 2, int(sr * fade_ms / 1000))
    if fade_samples > 0:
        denom = max(1, fade_samples - 1)
        for i in range(fade_samples):
            factor = i / denom if fade_samples > 1 else 0.0
            trimmed[i] *= factor
            trimmed[len(trimmed) - 1 - i] *= factor
    return trimmed


def audit_audio_chunk(
    wav,
    sr: int,
    text: str,
    qa_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """Verify amplitude, dead internal silence <= 2.5s, anti-babble, and anti-truncation bounds."""
    cfg = qa_cfg or {}
    min_dur = float(cfg.get("min_duration_sec", 0.25))
    min_peak = float(cfg.get("min_peak_amp", 0.015))
    min_rms = float(cfg.get("min_rms_amp", 0.0025))
    max_gap_limit = float(cfg.get("max_internal_gap_sec", 2.5))
    silence_amp = float(cfg.get("silence_block_amp", 0.0036))
    max_sec_per_char = float(cfg.get("max_sec_per_char", 0.25))
    max_sec_grace = float(cfg.get("max_sec_grace", 10.0))
    min_chars = int(cfg.get("min_chars_for_truncation_check", 25))
    min_sec_per_char = float(cfg.get("min_sec_per_char", 0.048))

    np = _try_import_numpy()
    if np is not None:
        arr = np.asarray(wav, dtype=np.float32).reshape(-1)
        n_samples = int(arr.size)
        if n_samples == 0 or sr <= 0:
            return False, "Empty audio"
        dur = n_samples / sr
        if dur < min_dur:
            return False, f"Duration too short ({dur:.2f}s < {min_dur:.2f}s)"

        peak = float(np.max(np.abs(arr)))
        rms = float(np.sqrt(np.mean(arr * arr)))
        if peak < min_peak or rms < min_rms:
            return False, f"Audio too quiet (peak={peak:.4f}, rms={rms:.4f})"

        block = max(1, int(sr * 0.05))
        silent_blocks = 0
        max_silent_blocks = 0
        for i in range(0, n_samples, block):
            chunk = arr[i : i + block]
            if float(np.max(np.abs(chunk))) <= silence_amp:
                silent_blocks += 1
                if silent_blocks > max_silent_blocks:
                    max_silent_blocks = silent_blocks
            else:
                silent_blocks = 0
    else:
        arr = _to_float32_1d(wav)
        n_samples = len(arr)
        if n_samples == 0 or sr <= 0:
            return False, "Empty audio"
        dur = n_samples / sr
        if dur < min_dur:
            return False, f"Duration too short ({dur:.2f}s < {min_dur:.2f}s)"

        peak = max(abs(s) for s in arr)
        rms = math.sqrt(sum(s * s for s in arr) / n_samples)
        if peak < min_peak or rms < min_rms:
            return False, f"Audio too quiet (peak={peak:.4f}, rms={rms:.4f})"

        block = max(1, int(sr * 0.05))
        silent_blocks = 0
        max_silent_blocks = 0
        for i in range(0, n_samples, block):
            chunk = arr[i : i + block]
            if max(abs(s) for s in chunk) <= silence_amp:
                silent_blocks += 1
                if silent_blocks > max_silent_blocks:
                    max_silent_blocks = silent_blocks
            else:
                silent_blocks = 0

    max_gap_sec = max_silent_blocks * 0.05
    if max_gap_sec > max_gap_limit:
        return False, f"Abnormal internal dead silence ({max_gap_sec:.2f}s > {max_gap_limit:.2f}s)"

    chars = len(re.sub(r"\s+", " ", text).strip())
    max_sane = max(14.0, chars * max_sec_per_char + max_sec_grace)
    if dur > max_sane:
        return False, f"Suspected loop/babble ({dur:.1f}s > {max_sane:.1f}s for {chars} chars)"
    if chars >= min_chars and dur < chars * min_sec_per_char:
        return False, f"Suspected truncated audio ({dur:.1f}s for {chars} chars)"

    return True, f"OK (dur={dur:.2f}s, peak={peak:.3f}, rms={rms:.3f}, max_gap={max_gap_sec:.2f}s)"


def create_tts_instance(
    mode: str = "v3turbo",
    backend: str = "auto",
    precision: str = "fp32",
    threads: int = 4,
):
    resolve_cit_src()
    from vieneu import Vieneu

    kwargs: Dict[str, Any] = {"mode": mode, "threads": threads}
    if mode == "v3turbo":
        kwargs.update({"backend": backend, "precision": precision})
    return Vieneu(**kwargs)


def _write_sidecar_atomic(path: Path, payload: Dict[str, Any]) -> None:
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    assert_zero_gmail_leak(serialized, label=str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    os.replace(tmp_path, path)


def _can_skip_existing_mp3(
    out_mp3: Path,
    txt_path: Path,
    expected_hash: str,
    is_subset: bool,
    total_source_paragraphs: int,
    expected_paragraphs: int,
    qa_cfg: Dict[str, Any],
) -> Tuple[bool, str]:
    """Allow SKIP only when MP3 exists, sidecar matches 100% hash & full-talk status, and live QA passes."""
    if not out_mp3.is_file() or out_mp3.stat().st_size <= 10_000:
        return False, "missing or too-small MP3"

    sidecar_path, sidecar = load_audio_sidecar(out_mp3)
    if sidecar is None or sidecar_path is None:
        return False, "missing sidecar metadata/timestamps JSON"

    if sidecar.get("contentHash") != expected_hash:
        return False, "transcript/config content hash changed"

    if is_subset_sidecar(sidecar) != is_subset:
        return False, "existing file is subset/sample while full talk requested"

    if not sidecar.get("qaPassed"):
        return False, "existing sidecar is not marked qaPassed=true"

    if sidecar.get("assembledParagraphs") != expected_paragraphs:
        return False, "assembled paragraph count mismatch"

    if not is_subset and sidecar.get("totalSourceParagraphs") != total_source_paragraphs:
        return False, "source paragraph count mismatch"

    try:
        qa_report = audit_mp3_deliverable(
            out_mp3,
            text_path=txt_path,
            timestamps_path=sidecar_path,
            qa_cfg=qa_cfg,
            allow_subset=is_subset,
        )
    except Exception as exc:
        return False, f"live QA check error: {exc}"

    if not qa_report["passed"]:
        return False, f"live QA failed: {qa_report['issues']}"

    return True, f"hash={expected_hash[:12]} and full QA passed"


def synthesize_talk(
    talk_id: str,
    content_repo: Path,
    tts,
    pdict,
    cfg: Dict[str, Any],
    output_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    cache_dir: Optional[Path] = None,
    segments_spec: Optional[str] = None,
    max_segments: Optional[int] = None,
    force: bool = False,
    keep_cache: bool = True,
) -> Path:
    tts_cfg = cfg["tts"]
    qa_cfg = cfg["qa"]
    series_folder = str(cfg.get("series_folder", "Aung Thu Kha"))
    txt_path = discover_talk_transcript(content_repo, talk_id, series_folder=series_folder)
    stem = txt_path.name[: -len("_viet.txt")]

    target_dir = output_dir or (REPO_ROOT / "outputs")
    out_mp3 = output_path.resolve() if output_path is not None else (target_dir / f"{stem}_viet.mp3").resolve()
    timestamps_path = timestamps_path_for_mp3(out_mp3)

    max_chunk_chars = int(tts_cfg.get("max_chunk_chars", 240))
    chunk_groups, applied_paragraphs, paragraph_metas, total_source_paragraphs = prepare_talk_plan(
        txt_path.read_text(encoding="utf-8"),
        pdict,
        max_chunk_chars=max_chunk_chars,
        segments_spec=segments_spec,
        max_segments=max_segments,
    )
    leftover_pali, en_spans = validate_prepared_paragraphs(applied_paragraphs)
    if leftover_pali > 0 or en_spans:
        raise RuntimeError(
            f"Pre-flight Pāli/G2P validation failed for {talk_id}: "
            f"leftover_pali={leftover_pali}, en_spans={en_spans[:10]}"
        )

    is_subset = segments_spec is not None or max_segments is not None
    sr = int(getattr(tts, "sample_rate", 48_000))
    mode = str(tts_cfg.get("mode", "v3turbo"))
    backend = str(getattr(tts, "backend", tts_cfg.get("backend", "auto")))
    precision = str(tts_cfg.get("precision", "fp32"))
    voice = str(tts_cfg.get("voice", "Thái Sơn"))
    bitrate = str(tts_cfg.get("bitrate", "64k"))
    out_sr = int(tts_cfg.get("sample_rate_out", 24_000))
    para_pause_ms = int(tts_cfg.get("paragraph_pause_ms", 500))
    sent_pause_ms = int(tts_cfg.get("sentence_pause_ms", 200))
    trim_thresh = float(tts_cfg.get("trim_threshold", 0.0005))
    trim_pad_ms = int(tts_cfg.get("trim_pad_ms", 80))
    fade_ms = int(tts_cfg.get("fade_ms", 6))
    temps = list(tts_cfg.get("retry_temperatures", [0.75, 0.65, 0.55]))
    max_retries = int(tts_cfg.get("max_retries", len(temps)))

    content_hash = compute_synthesis_content_hash(
        applied_paragraphs=applied_paragraphs,
        voice=voice,
        mode=mode,
        precision=precision,
        bitrate=bitrate,
        segments_spec=segments_spec,
        max_segments=max_segments,
    )

    if not force:
        can_skip, skip_reason = _can_skip_existing_mp3(
            out_mp3=out_mp3,
            txt_path=txt_path,
            expected_hash=content_hash,
            is_subset=is_subset,
            total_source_paragraphs=total_source_paragraphs,
            expected_paragraphs=len(applied_paragraphs),
            qa_cfg=qa_cfg,
        )
        if can_skip:
            print(f"SKIP {talk_id}: {out_mp3} already up-to-date ({skip_reason}).")
            return out_mp3
        if out_mp3.exists():
            print(
                f"REBUILD {talk_id}: {out_mp3} invalidated ({skip_reason}); regenerating from SHA-256 chunk cache.",
                flush=True,
            )

    base_cache = cache_dir or (REPO_ROOT / ".tts_cache")
    talk_cache_dir = base_cache / (f"talk_{talk_id}_sample" if is_subset else f"talk_{talk_id}")
    talk_cache_dir.mkdir(parents=True, exist_ok=True)

    paragraph_plan: List[Tuple[Dict[str, Any], str, List[Tuple[Path, str]]]] = []
    flat_items: List[Tuple[Path, str]] = []
    for group, pmeta, spoken_para in zip(chunk_groups, paragraph_metas, applied_paragraphs):
        chunk_entries: List[Tuple[Path, str]] = []
        for chunk_text in group:
            key = chunk_cache_key(mode, backend, precision, voice, chunk_text)
            cpath = talk_cache_dir / f"chunk_{key}.wav"
            chunk_entries.append((cpath, chunk_text))
            flat_items.append((cpath, chunk_text))
        paragraph_plan.append((pmeta, spoken_para, chunk_entries))

    t_talk_start = time.time()
    total_chunks = len(flat_items)
    cache_hits = 0

    for idx, (cpath, chunk_text) in enumerate(flat_items, start=1):
        if cpath.exists() and not force:
            cached_wav, cached_sr = _read_wav(cpath)
            if cached_sr == sr:
                ok, _ = audit_audio_chunk(cached_wav, sr, chunk_text, qa_cfg=qa_cfg)
                if ok:
                    cache_hits += 1
                    continue
            cpath.unlink(missing_ok=True)

        generated = None
        last_err = "unknown"
        for attempt in range(max_retries):
            t0 = time.time()
            infer_kwargs: Dict[str, Any] = {
                "voice": voice,
                "max_chars": 140 if sr == 24_000 else max_chunk_chars,
            }
            if sr != 24_000:
                infer_kwargs["temperature"] = temps[min(attempt, len(temps) - 1)]
            raw_wav = tts.infer(chunk_text, **infer_kwargs)
            trimmed = trim_and_fade_audio(
                raw_wav, sr, threshold=trim_thresh, keep_pad_ms=trim_pad_ms, fade_ms=fade_ms
            )
            ok, reason = audit_audio_chunk(trimmed, sr, chunk_text, qa_cfg=qa_cfg)
            elapsed = time.time() - t0
            if ok:
                generated = trimmed
                dur = _wav_len(trimmed) / sr
                print(
                    f"  [{talk_id}] chunk {idx}/{total_chunks}: {dur:.1f}s in {elapsed:.1f}s "
                    f"(RTF={elapsed/max(dur, 0.01):.2f}) | {chunk_text[:60]}",
                    flush=True,
                )
                break
            last_err = reason
            print(
                f"  WARN [{talk_id}] chunk {idx}/{total_chunks} attempt {attempt + 1}/{max_retries} failed ({reason})",
                file=sys.stderr,
                flush=True,
            )

        if generated is None:
            raise RuntimeError(f"Talk {talk_id} chunk {idx}/{total_chunks} failed acoustic QA: {last_err}")

        tmp_wav = cpath.with_suffix(".wav.tmp")
        _write_wav_pcm16(tmp_wav, generated, sr)
        os.replace(tmp_wav, cpath)

    # Pre-merge verification pass & sample-accurate paragraph timestamp mapping
    assembled_parts: List[Any] = []
    timestamp_segments: List[Dict[str, Any]] = []
    cursor_samples = 0
    assembled_chunks = 0
    assembled_paragraphs = 0
    sent_pause_samples = int(sr * sent_pause_ms / 1000) if sent_pause_ms > 0 else 0
    para_pause_samples_cfg = int(sr * para_pause_ms / 1000) if para_pause_ms > 0 else 0

    for p_idx, (pmeta, spoken_para, chunk_entries) in enumerate(paragraph_plan):
        para_start_samples = cursor_samples
        for c_idx, (cpath, chunk_text) in enumerate(chunk_entries):
            assembled_chunks += 1
            wav_arr, wav_sr = _read_wav(cpath)
            if wav_sr != sr:
                raise RuntimeError(
                    f"Pre-merge sample rate mismatch on chunk {assembled_chunks}: {wav_sr} != {sr}"
                )
            ok, reason = audit_audio_chunk(wav_arr, sr, chunk_text, qa_cfg=qa_cfg)
            if not ok:
                raise RuntimeError(f"Pre-merge audit failed on chunk {assembled_chunks}: {reason}")
            assembled_parts.append(wav_arr)
            cursor_samples += _wav_len(wav_arr)

            is_last_in_para = c_idx == len(chunk_entries) - 1
            if not is_last_in_para and sent_pause_samples > 0:
                assembled_parts.append(_zeros_wav(sent_pause_samples))
                cursor_samples += sent_pause_samples

        para_end_samples = cursor_samples
        is_last_para = p_idx == len(paragraph_plan) - 1
        pause_after_samples = 0 if is_last_para else para_pause_samples_cfg
        if pause_after_samples > 0:
            assembled_parts.append(_zeros_wav(pause_after_samples))
            cursor_samples += pause_after_samples

        timestamp_segments.append(
            {
                "paragraphIndex": pmeta["paragraphIndex"],
                "originalTimestamp": pmeta["originalTimestamp"],
                "originalTimestampSec": pmeta["originalTimestampSec"],
                "startSec": round(para_start_samples / sr, 3),
                "endSec": round(para_end_samples / sr, 3),
                "durationSec": round((para_end_samples - para_start_samples) / sr, 3),
                "pauseAfterSec": round(pause_after_samples / sr, 3),
                "chunkCount": len(chunk_entries),
                "charCount": len(spoken_para),
            }
        )
        assembled_paragraphs += 1

    if assembled_chunks != total_chunks:
        raise RuntimeError(
            f"Talk {talk_id} assembled chunk count mismatch: {assembled_chunks} != {total_chunks}"
        )
    if assembled_paragraphs != len(applied_paragraphs):
        raise RuntimeError(
            f"Talk {talk_id} assembled paragraph count mismatch: {assembled_paragraphs} != {len(applied_paragraphs)}"
        )
    if not is_subset and assembled_paragraphs != total_source_paragraphs:
        raise RuntimeError(
            f"Talk {talk_id} full-talk paragraph coverage mismatch: "
            f"{assembled_paragraphs} != {total_source_paragraphs} in {txt_path.name}"
        )

    full_wav = _concat_wavs(assembled_parts)
    total_wav_samples = _wav_len(full_wav)
    if total_wav_samples != cursor_samples:
        raise RuntimeError(
            f"Talk {talk_id} WAV sample counter drift: {total_wav_samples} != {cursor_samples}"
        )

    combined_wav = talk_cache_dir / f"{stem}_combined.wav"
    _write_wav_pcm16(combined_wav, full_wav, sr)

    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp3 = talk_cache_dir / f"{stem}_viet.tmp.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(combined_wav),
            "-ac",
            "1",
            "-ar",
            str(out_sr),
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            str(tmp_mp3),
        ],
        check=True,
    )
    os.replace(tmp_mp3, out_mp3)

    wav_duration_sec = round(total_wav_samples / sr, 3)
    sidecar_payload: Dict[str, Any] = {
        "schemaVersion": 1,
        "talkId": talk_id,
        "stem": stem,
        "contentHash": content_hash,
        "voice": voice,
        "mode": mode,
        "precision": precision,
        "bitrate": bitrate,
        "sampleRate": sr,
        "outputSampleRate": out_sr,
        "isSubset": is_subset,
        "segmentsSpec": segments_spec,
        "maxSegments": max_segments,
        "totalSourceParagraphs": total_source_paragraphs,
        "expectedParagraphs": len(applied_paragraphs),
        "assembledParagraphs": assembled_paragraphs,
        "totalChunks": total_chunks,
        "assembledChunks": assembled_chunks,
        "durationSec": wav_duration_sec,
        "qaPassed": False,
        "segments": timestamp_segments,
    }
    _write_sidecar_atomic(timestamps_path, sidecar_payload)

    qa_report = audit_mp3_deliverable(
        out_mp3,
        text_path=txt_path,
        timestamps_path=timestamps_path,
        qa_cfg=qa_cfg,
        allow_subset=is_subset,
    )
    sidecar_payload["qaPassed"] = bool(qa_report["passed"])
    _write_sidecar_atomic(timestamps_path, sidecar_payload)

    if not keep_cache:
        import shutil

        shutil.rmtree(talk_cache_dir, ignore_errors=True)
    else:
        combined_wav.unlink(missing_ok=True)

    if not qa_report["passed"]:
        raise RuntimeError(f"Post-synthesis QA failed for {talk_id}: {qa_report['issues']}")

    wall_min = (time.time() - t_talk_start) / 60.0
    audio_min = (total_wav_samples / sr) / 60.0
    size_mb = out_mp3.stat().st_size / (1024 * 1024)
    print(
        f"DONE {talk_id} -> {out_mp3} ({audio_min:.2f} min audio, {size_mb:.2f} MB @ {bitrate}, "
        f"paragraphs={assembled_paragraphs}/{total_source_paragraphs}, "
        f"cache_hits={cache_hits}/{total_chunks}, wall={wall_min:.2f} min, "
        f"timestamps={timestamps_path.name})",
        flush=True,
    )
    return out_mp3


def main() -> int:
    parser = argparse.ArgumentParser(description="Synthesize Vietnamese Dhamma TTS via CIT Voice Studio.")
    parser.add_argument("--content-repo", default=None, help="Path to theartofnoting/dhamma_content")
    parser.add_argument("--config", default=None, help="Optional pipeline_config.json override")
    parser.add_argument("--talks", default="1.004", help="Comma-separated talk IDs or 'pending'")
    parser.add_argument("--dict", default=str(DEFAULT_DICT_PATH), help="CIT pronunciation CSV path")
    parser.add_argument("--mode", choices=["v3turbo", "v3nano"], default=None)
    parser.add_argument("--backend", choices=["auto", "onnx", "pytorch"], default=None)
    parser.add_argument("--precision", choices=["fp32", "int8"], default=None)
    parser.add_argument("--voice", default=None)
    parser.add_argument("--bitrate", default=None)
    parser.add_argument("--threads", type=int, default=None)
    parser.add_argument("--segments", default=None, help="Optional indices/ranges (e.g. 0,82-88)")
    parser.add_argument("--max-segments", type=int, default=None)
    parser.add_argument("--output", default=None, help="Custom MP3 path (single talk only)")
    parser.add_argument("--output-dir", default=None, help="Output directory when rendering multiple talks")
    parser.add_argument("--cache-dir", default=None, help="Persistent chunk cache directory")
    parser.add_argument("--keep-cache", action="store_true", default=True)
    parser.add_argument("--no-cache-cleanup", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Print chunk plan without invoking TTS model")
    args = parser.parse_args()

    cfg = load_config(Path(args.config).resolve() if args.config else None)
    tts_cfg = cfg["tts"]
    for key, val in [
        ("mode", args.mode),
        ("backend", args.backend),
        ("precision", args.precision),
        ("voice", args.voice),
        ("bitrate", args.bitrate),
        ("threads", args.threads),
    ]:
        if val is not None:
            tts_cfg[key] = val

    content_repo = resolve_content_repo(args.content_repo)
    talk_ids = (
        discover_pending_talks(content_repo)
        if args.talks.strip().lower() == "pending"
        else [t.strip() for t in args.talks.split(",") if t.strip()]
    )
    if not talk_ids:
        print("No target talks found.")
        return 0
    if args.output and len(talk_ids) != 1:
        print("ERROR: --output can only be used with a single talk ID.", file=sys.stderr)
        return 1
    if args.segments is not None and args.max_segments is not None:
        print("ERROR: --segments and --max-segments cannot be combined.", file=sys.stderr)
        return 1

    dict_path = Path(args.dict).resolve()
    pdict = load_pronunciation_dict(dict_path)

    if args.validate_only or args.dry_run:
        has_err = False
        series_folder = str(cfg.get("series_folder", "Aung Thu Kha"))
        for tid in talk_ids:
            txt_path = discover_talk_transcript(content_repo, tid, series_folder=series_folder)
            chunk_groups, applied = prepare_talk_chunks(
                txt_path.read_text(encoding="utf-8"),
                pdict,
                max_chunk_chars=int(tts_cfg.get("max_chunk_chars", 240)),
                segments_spec=args.segments,
                max_segments=args.max_segments,
            )
            leftover, en_spans = validate_prepared_paragraphs(applied)
            total_chunks = sum(len(g) for g in chunk_groups)
            print(
                f"VALIDATE {tid}: {len(applied)} paragraphs, {total_chunks} chunks, "
                f"leftover_pali={leftover}, en_spans={len(en_spans)} {en_spans[:10]}"
            )
            if args.dry_run:
                for gi, group in enumerate(chunk_groups[:5]):
                    for ci, ch in enumerate(group):
                        print(f"  [p{gi}.{ci}] ({len(ch)}c) {ch[:100]}")
            if leftover > 0 or en_spans:
                has_err = True
        return 1 if has_err else 0

    tts = create_tts_instance(
        mode=str(tts_cfg["mode"]),
        backend=str(tts_cfg["backend"]),
        precision=str(tts_cfg["precision"]),
        threads=int(tts_cfg["threads"]),
    )

    out_path = Path(args.output) if args.output else None
    out_dir = Path(args.output_dir) if args.output_dir else None
    cache_dir = Path(args.cache_dir) if args.cache_dir else None

    for tid in talk_ids:
        synthesize_talk(
            talk_id=tid,
            content_repo=content_repo,
            tts=tts,
            pdict=pdict,
            cfg=cfg,
            output_path=out_path,
            output_dir=out_dir,
            cache_dir=cache_dir,
            segments_spec=args.segments,
            max_segments=args.max_segments,
            force=args.force,
            keep_cache=True if args.keep_cache or args.no_cache_cleanup else False,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
