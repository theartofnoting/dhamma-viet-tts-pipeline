"""Production CIT Voice Studio TTS engine with SHA-256 chunk caching, acoustic QA, and lossless stitching."""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .common import (
    PALI_DIACRITIC_RE,
    REPO_ROOT,
    discover_pending_talks,
    discover_talk_transcript,
    extract_vietnamese_paragraphs,
    load_config,
    parse_segment_spec,
    resolve_cit_src,
    resolve_content_repo,
    split_paragraph_for_tts,
)

DEFAULT_DICT_PATH = REPO_ROOT / "dictionaries" / "pali_viet_tts_dictionary.csv"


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


def prepare_talk_chunks(
    raw_text: str,
    pdict,
    max_chunk_chars: int = 240,
    segments_spec: Optional[str] = None,
    max_segments: Optional[int] = None,
) -> Tuple[List[List[str]], List[str]]:
    """Prepare paragraphs -> chunks without dropping words, applying PronunciationDict per paragraph."""
    paragraphs = extract_vietnamese_paragraphs(raw_text)
    if segments_spec is not None:
        selected = parse_segment_spec(segments_spec, len(paragraphs))
        paragraphs = [paragraphs[i] for i in selected]
    elif max_segments is not None:
        paragraphs = paragraphs[:max_segments]

    applied_paragraphs: List[str] = []
    chunk_groups: List[List[str]] = []
    for para in paragraphs:
        spoken = pdict.apply(para)
        spoken = re.sub(r"[ \t]{2,}", " ", spoken)
        spoken = re.sub(r"\s+([,.;:!?])", r"\1", spoken).strip()
        if not spoken:
            continue
        applied_paragraphs.append(spoken)
        chunks = split_paragraph_for_tts(spoken, max_chars=max_chunk_chars)
        if chunks:
            chunk_groups.append(chunks)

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


def trim_and_fade_audio(
    wav,
    sr: int,
    threshold: float = 0.0005,
    keep_pad_ms: int = 80,
    fade_ms: int = 6,
):
    import numpy as np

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


def audit_audio_chunk(
    wav,
    sr: int,
    text: str,
    qa_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """Verify amplitude, dead internal silence <= 2.5s, anti-babble, and anti-truncation bounds."""
    import numpy as np

    cfg = qa_cfg or {}
    min_dur = float(cfg.get("min_duration_sec", 0.25))
    min_peak = float(cfg.get("min_peak_amp", 0.015))
    min_rms = float(cfg.get("min_rms_amp", 0.0025))
    max_gap_limit = float(cfg.get("max_internal_gap_sec", 2.5))
    silence_amp = float(cfg.get("silence_block_amp", 0.0036))
    max_sec_per_char = float(cfg.get("max_sec_per_char", 0.25))
    max_sec_grace = float(cfg.get("max_sec_grace", 10.0))
    min_chars = int(cfg.get("min_chars_for_truncation_check", 60))
    min_sec_per_char = float(cfg.get("min_sec_per_char", 0.022))

    arr = np.asarray(wav, dtype=np.float32).reshape(-1)
    if arr.size == 0 or sr <= 0:
        return False, "Empty audio"
    dur = arr.size / sr
    if dur < min_dur:
        return False, f"Duration too short ({dur:.2f}s < {min_dur:.2f}s)"

    peak = float(np.max(np.abs(arr)))
    rms = float(np.sqrt(np.mean(arr * arr)))
    if peak < min_peak or rms < min_rms:
        return False, f"Audio too quiet (peak={peak:.4f}, rms={rms:.4f})"

    # Check longest internal dead silence across 50ms blocks (mirrors make_tts.py check)
    block = max(1, int(sr * 0.05))
    silent_blocks = 0
    max_silent_blocks = 0
    for i in range(0, arr.size, block):
        chunk = arr[i : i + block]
        if float(np.max(np.abs(chunk))) <= silence_amp:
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
    import numpy as np
    import soundfile as sf

    tts_cfg = cfg["tts"]
    qa_cfg = cfg["qa"]
    series_folder = str(cfg.get("series_folder", "Aung Thu Kha"))
    txt_path = discover_talk_transcript(content_repo, talk_id, series_folder=series_folder)
    stem = txt_path.name[: -len("_viet.txt")]

    target_dir = output_dir or (REPO_ROOT / "outputs")
    out_mp3 = output_path.resolve() if output_path is not None else (target_dir / f"{stem}_viet.mp3").resolve()
    if out_mp3.exists() and out_mp3.stat().st_size > 10_000 and not force:
        print(f"SKIP {talk_id}: {out_mp3} already exists (pass --force to overwrite).")
        return out_mp3

    max_chunk_chars = int(tts_cfg.get("max_chunk_chars", 240))
    chunk_groups, applied_paragraphs = prepare_talk_chunks(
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
    base_cache = cache_dir or (REPO_ROOT / ".tts_cache")
    talk_cache_dir = base_cache / (f"talk_{talk_id}_sample" if is_subset else f"talk_{talk_id}")
    talk_cache_dir.mkdir(parents=True, exist_ok=True)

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

    flat_items: List[Tuple[Path, str, int]] = []
    for p_idx, group in enumerate(chunk_groups):
        for c_idx, chunk_text in enumerate(group):
            is_last_in_para = c_idx == len(group) - 1
            is_last_overall = p_idx == len(chunk_groups) - 1 and is_last_in_para
            pause_ms = 0 if is_last_overall else (para_pause_ms if is_last_in_para else sent_pause_ms)
            key = chunk_cache_key(mode, backend, precision, voice, chunk_text)
            cpath = talk_cache_dir / f"chunk_{key}.wav"
            flat_items.append((cpath, chunk_text, pause_ms))

    t_talk_start = time.time()
    total_chunks = len(flat_items)
    cache_hits = 0

    for idx, (cpath, chunk_text, _) in enumerate(flat_items, start=1):
        if cpath.exists() and not force:
            cached_wav, cached_sr = sf.read(str(cpath), dtype="float32")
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
                dur = trimmed.size / sr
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
        sf.write(str(tmp_wav), generated, sr, subtype="PCM_16")
        os.replace(tmp_wav, cpath)

    # Pre-merge verification pass across all chunks in playback order
    assembled_parts: List[np.ndarray] = []
    for idx, (cpath, chunk_text, pause_ms) in enumerate(flat_items, start=1):
        wav_arr, wav_sr = sf.read(str(cpath), dtype="float32")
        if wav_sr != sr:
            raise RuntimeError(f"Pre-merge sample rate mismatch on chunk {idx}: {wav_sr} != {sr}")
        ok, reason = audit_audio_chunk(wav_arr, sr, chunk_text, qa_cfg=qa_cfg)
        if not ok:
            raise RuntimeError(f"Pre-merge audit failed on chunk {idx}: {reason}")
        assembled_parts.append(wav_arr)
        if pause_ms > 0:
            assembled_parts.append(np.zeros(int(sr * pause_ms / 1000), dtype=np.float32))

    full_wav = np.concatenate(assembled_parts) if assembled_parts else np.array([], dtype=np.float32)
    combined_wav = talk_cache_dir / f"{stem}_combined.wav"
    sf.write(str(combined_wav), full_wav, sr, subtype="PCM_16")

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

    if not keep_cache:
        import shutil

        shutil.rmtree(talk_cache_dir, ignore_errors=True)
    else:
        combined_wav.unlink(missing_ok=True)

    wall_min = (time.time() - t_talk_start) / 60.0
    audio_min = (full_wav.size / sr) / 60.0
    size_mb = out_mp3.stat().st_size / (1024 * 1024)
    print(
        f"DONE {talk_id} -> {out_mp3} ({audio_min:.2f} min audio, {size_mb:.2f} MB @ {bitrate}, "
        f"cache_hits={cache_hits}/{total_chunks}, wall={wall_min:.2f} min)",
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
