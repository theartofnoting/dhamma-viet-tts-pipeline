"""Automated MP3 structural, loudness, duration-ratio QA & 30-second spot-check clip extractor."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import extract_vietnamese_paragraphs, load_config


def probe_audio(mp3_path: Path) -> Dict[str, Any]:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size,bit_rate:stream=codec_name,channels,sample_rate",
            "-of",
            "json",
            str(mp3_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    stream0 = streams[0] if streams else {}
    return {
        "codec_name": stream0.get("codec_name"),
        "channels": int(stream0.get("channels") or 0),
        "sample_rate": int(stream0.get("sample_rate") or 0),
        "duration_sec": float(fmt.get("duration") or 0.0),
        "size_bytes": int(fmt.get("size") or mp3_path.stat().st_size),
        "bit_rate": int(fmt.get("bit_rate") or 0),
    }


def detect_volume(mp3_path: Path) -> Dict[str, float]:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(mp3_path),
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    stderr = proc.stderr or ""
    mean_match = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", stderr)
    max_match = re.search(r"max_volume:\s*([-\d.]+)\s*dB", stderr)
    return {
        "mean_volume_db": float(mean_match.group(1)) if mean_match else -99.0,
        "max_volume_db": float(max_match.group(1)) if max_match else -99.0,
    }


def extract_spot_check_clips(
    mp3_path: Path,
    out_dir: Path,
    duration_sec: float,
    clip_sec: int = 30,
) -> List[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    clips: List[Path] = []
    if duration_sec <= clip_sec + 5:
        starts = [("full", 0.0, min(float(clip_sec), duration_sec))]
    else:
        mid_start = max(0.0, (duration_sec - clip_sec) / 2.0)
        end_start = max(0.0, duration_sec - clip_sec)
        starts = [
            ("01_start", 0.0, float(clip_sec)),
            ("02_middle", mid_start, float(clip_sec)),
            ("03_end", end_start, float(clip_sec)),
        ]

    for label, start_sec, seg_len in starts:
        dest = out_dir / f"{mp3_path.stem}_{label}.mp3"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{start_sec:.2f}",
                "-t",
                f"{seg_len:.2f}",
                "-i",
                str(mp3_path),
                "-c:a",
                "libmp3lame",
                "-b:a",
                "64k",
                str(dest),
            ],
            check=True,
        )
        clips.append(dest)
    return clips


def audit_mp3_deliverable(
    mp3_path: Path,
    text_path: Optional[Path] = None,
    extract_clips_dir: Optional[Path] = None,
    qa_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    cfg = qa_cfg or load_config().get("qa", {})
    if not mp3_path.is_file() or mp3_path.stat().st_size == 0:
        raise FileNotFoundError(f"Missing or empty MP3 file: {mp3_path}")

    meta = probe_audio(mp3_path)
    vol = detect_volume(mp3_path)
    issues: List[str] = []

    if meta["codec_name"] != "mp3":
        issues.append(f"Unexpected codec '{meta['codec_name']}' (expected 'mp3')")
    if meta["channels"] != 1:
        issues.append(f"Expected mono (1 channel), got {meta['channels']}")
    if meta["sample_rate"] != 24000:
        issues.append(f"Expected 24000 Hz sample rate, got {meta['sample_rate']}")
    if meta["duration_sec"] <= 0.5:
        issues.append(f"Audio too short ({meta['duration_sec']:.2f}s)")

    min_db = float(cfg.get("expected_mean_volume_min_db", -24.0))
    max_db = float(cfg.get("expected_mean_volume_max_db", -12.0))
    if not (min_db <= vol["mean_volume_db"] <= max_db):
        issues.append(
            f"Mean loudness {vol['mean_volume_db']:.1f} dB outside expected [{min_db}, {max_db}] dB"
        )
    if vol["max_volume_db"] > 0.5:
        issues.append(f"Peak clipping detected ({vol['max_volume_db']:.1f} dB > 0.5 dB)")

    text_stats: Optional[Dict[str, Any]] = None
    if text_path is not None and text_path.is_file():
        paras = extract_vietnamese_paragraphs(text_path.read_text(encoding="utf-8"))
        char_count = sum(len(p) for p in paras)
        dur = meta["duration_sec"]
        chars_per_sec = char_count / dur if dur > 0 else 0.0
        text_stats = {
            "paragraphs": len(paras),
            "chars": char_count,
            "chars_per_sec": round(chars_per_sec, 2),
        }
        if char_count >= 500 and dur < char_count * float(cfg.get("min_sec_per_char", 0.022)):
            issues.append(
                f"Suspected truncation: {dur:.1f}s is too short for {char_count} spoken chars"
            )
        max_allowed = max(30.0, char_count * float(cfg.get("max_sec_per_char", 0.25)) + 20.0)
        if dur > max_allowed:
            issues.append(
                f"Suspected runaway/looping: {dur:.1f}s exceeds max {max_allowed:.1f}s for {char_count} chars"
            )

    clips: List[str] = []
    if extract_clips_dir is not None:
        clip_paths = extract_spot_check_clips(
            mp3_path,
            extract_clips_dir,
            meta["duration_sec"],
            clip_sec=int(cfg.get("spot_check_clip_sec", 30)),
        )
        clips = [str(p) for p in clip_paths]

    return {
        "file": str(mp3_path),
        "passed": len(issues) == 0,
        "issues": issues,
        "audio": meta,
        "loudness": vol,
        "text": text_stats,
        "spot_check_clips": clips,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit synthesized Vietnamese MP3 deliverable.")
    parser.add_argument("mp3", help="Path to MP3 file to inspect")
    parser.add_argument("--text", default=None, help="Optional corresponding *_viet.txt transcript")
    parser.add_argument("--extract-clips", default=None, help="Optional dir for 30s start/middle/end clips")
    args = parser.parse_args()

    result = audit_mp3_deliverable(
        Path(args.mp3).resolve(),
        text_path=Path(args.text).resolve() if args.text else None,
        extract_clips_dir=Path(args.extract_clips).resolve() if args.extract_clips else None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
