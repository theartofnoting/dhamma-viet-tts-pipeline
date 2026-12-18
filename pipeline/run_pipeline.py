"""End-to-end orchestrator: dictionary sync -> pre-flight check -> synthesis -> QA -> optional publish."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .cit_tts_engine import (
    audit_pronunciation_paragraphs,
    create_tts_instance,
    load_pronunciation_dict,
    prepare_talk_chunks,
    synthesize_talk,
)
from .common import (
    REPO_ROOT,
    discover_pending_talks,
    discover_talk_transcript,
    load_config,
    resolve_content_repo,
    timestamps_path_for_mp3,
)
from .qa_audio import audit_mp3_deliverable
from .sync_dict_from_content import PIPELINE_CSV, sync_and_validate


def run_orchestrator(
    content_repo: Path,
    talks_spec: str = "1.004",
    output_dir: Optional[Path] = None,
    cache_dir: Optional[Path] = None,
    clips_dir: Optional[Path] = None,
    validate_only: bool = False,
    dry_run: bool = False,
    skip_dict_sync: bool = False,
    push_dict_to_content: bool = False,
    force: bool = False,
    mode: Optional[str] = None,
    backend: Optional[str] = None,
    precision: Optional[str] = None,
    voice: Optional[str] = None,
    bitrate: Optional[str] = None,
    threads: Optional[int] = None,
    sort_order: str = "series_order",
    max_talks: int = 0,
    on_talk_complete: Optional[Callable[[Dict[str, Any]], Any]] = None,
) -> Dict[str, Any]:
    cfg = load_config()
    tts_cfg = cfg["tts"]
    for key, val in [
        ("mode", mode),
        ("backend", backend),
        ("precision", precision),
        ("voice", voice),
        ("bitrate", bitrate),
        ("threads", threads),
    ]:
        if val is not None:
            tts_cfg[key] = val

    if not skip_dict_sync:
        sync_and_validate(content_repo, csv_out=PIPELINE_CSV, push_to_content=push_dict_to_content)

    series_folder = str(cfg.get("series_folder", "Aung Thu Kha"))
    talk_ids = (
        discover_pending_talks(content_repo, series_folder=series_folder, sort_order=sort_order)
        if talks_spec.strip().lower() == "pending"
        else [t.strip() for t in talks_spec.split(",") if t.strip()]
    )
    if max_talks and max_talks > 0:
        talk_ids = talk_ids[:max_talks]
    if not talk_ids:
        return {"talks": [], "status": "no_talks_pending"}

    pdict = load_pronunciation_dict(PIPELINE_CSV)
    max_chunk_chars = int(tts_cfg.get("max_chunk_chars", 240))

    plan_entries: List[Dict[str, Any]] = []
    for tid in talk_ids:
        txt_path = discover_talk_transcript(content_repo, tid, series_folder=series_folder)
        groups, applied = prepare_talk_chunks(txt_path.read_text(encoding="utf-8"), pdict, max_chunk_chars=max_chunk_chars)
        audit = audit_pronunciation_paragraphs(applied)
        leftover = int(audit["leftover_pali"])
        unconverted_nums = list(audit["unconverted_talk_numbers"])
        en_spans = list(audit["en_spans"])
        suspicious_tokens = list(audit["suspicious_tokens"])
        title_preview = str(audit["title_preview"])

        if leftover > 0:
            raise RuntimeError(f"Talk {tid} has {leftover} paragraphs with leftover Pāli diacritics.")
        if unconverted_nums:
            raise RuntimeError(
                f"Talk {tid} has unconverted dotted talk numbers {unconverted_nums[:5]} that TTS could misread as thousands."
            )

        entry = {
            "talk_id": tid,
            "transcript": str(txt_path),
            "paragraphs": len(applied),
            "chunks": sum(len(g) for g in groups),
            "leftover_pali": leftover,
            "unconverted_talk_numbers": unconverted_nums,
            "en_spans": en_spans,
            "suspicious_tokens": suspicious_tokens,
            "title_preview": title_preview,
        }
        plan_entries.append(entry)
        print(
            f"READY {tid}: {entry['paragraphs']} paragraphs, {entry['chunks']} chunks, "
            f"leftover_pali={leftover}, en_spans={len(en_spans)}, "
            f"suspicious={len(suspicious_tokens)} | title={title_preview[:70]}",
            flush=True,
        )

    if validate_only or dry_run:
        return {"status": "validated", "talks": plan_entries}

    tts = create_tts_instance(
        mode=str(tts_cfg["mode"]),
        backend=str(tts_cfg["backend"]),
        precision=str(tts_cfg["precision"]),
        threads=int(tts_cfg["threads"]),
    )
    resolved_out_dir = output_dir or (REPO_ROOT / "outputs")
    resolved_cache_dir = cache_dir or (REPO_ROOT / ".tts_cache")

    results: List[Dict[str, Any]] = []
    for entry in plan_entries:
        tid = entry["talk_id"]
        txt_path = Path(entry["transcript"])
        mp3_path = synthesize_talk(
            talk_id=tid,
            content_repo=content_repo,
            tts=tts,
            pdict=pdict,
            cfg=cfg,
            output_dir=resolved_out_dir,
            cache_dir=resolved_cache_dir,
            force=force,
            keep_cache=True,
        )
        talk_clips_dir = (clips_dir / tid) if clips_dir is not None else None
        ts_path = timestamps_path_for_mp3(mp3_path)
        qa = audit_mp3_deliverable(
            mp3_path,
            text_path=txt_path,
            extract_clips_dir=talk_clips_dir,
            qa_cfg=cfg["qa"],
            timestamps_path=ts_path if ts_path.is_file() else None,
        )
        item: Dict[str, Any] = {
            "talk_id": tid,
            "mp3": str(mp3_path),
            "timestamps": str(ts_path) if ts_path.is_file() else None,
            "qa": qa,
        }
        if not qa["passed"]:
            raise RuntimeError(f"Post-synthesis QA failed for {tid}: {qa['issues']}")
        if on_talk_complete is not None:
            publish_res = on_talk_complete(item)
            if publish_res is not None:
                item["publish"] = publish_res
        results.append(item)

    return {"status": "completed", "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run full Vietnamese Dhamma TTS pipeline.")
    parser.add_argument("--content-repo", default=None, help="Path to theartofnoting/dhamma_content checkout")
    parser.add_argument("--talks", default="1.004", help="Comma-separated talk IDs or 'pending'")
    parser.add_argument("--sort-order", choices=["series_order", "shortest_first"], default="series_order")
    parser.add_argument("--max-talks", type=int, default=0, help="Max talks to process (0 = all)")
    parser.add_argument("--output-dir", default=None, help="Directory for output MP3 files")
    parser.add_argument("--cache-dir", default=None, help="Directory for persistent SHA-256 WAV chunks")
    parser.add_argument("--clips-dir", default=None, help="Optional directory to extract 30s spot-check clips")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-dict-sync", action="store_true")
    parser.add_argument("--push-dict-to-content", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--mode", choices=["v3turbo", "v3nano"], default=None)
    parser.add_argument("--backend", choices=["auto", "onnx", "pytorch"], default=None)
    parser.add_argument("--precision", choices=["fp32", "int8"], default=None)
    parser.add_argument("--voice", default=None)
    parser.add_argument("--bitrate", default=None)
    parser.add_argument("--threads", type=int, default=None)
    args = parser.parse_args()

    summary = run_orchestrator(
        content_repo=resolve_content_repo(args.content_repo),
        talks_spec=args.talks,
        output_dir=Path(args.output_dir).resolve() if args.output_dir else None,
        cache_dir=Path(args.cache_dir).resolve() if args.cache_dir else None,
        clips_dir=Path(args.clips_dir).resolve() if args.clips_dir else None,
        validate_only=args.validate_only,
        dry_run=args.dry_run,
        skip_dict_sync=args.skip_dict_sync,
        push_dict_to_content=args.push_dict_to_content,
        force=args.force,
        mode=args.mode,
        backend=args.backend,
        precision=args.precision,
        voice=args.voice,
        bitrate=args.bitrate,
        threads=args.threads,
        sort_order=args.sort_order,
        max_talks=args.max_talks,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
