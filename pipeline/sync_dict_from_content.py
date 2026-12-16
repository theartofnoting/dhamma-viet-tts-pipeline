"""Synchronize CIT Voice Studio Pāli/Burmese dictionary CSV against dhamma_content transcripts."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Tuple

from dictionaries.build_pali_viet_dict import build_dictionary

from .cit_tts_engine import load_pronunciation_dict, prepare_talk_chunks, validate_prepared_paragraphs
from .common import REPO_ROOT, assert_zero_gmail_leak, load_config, resolve_content_repo

PIPELINE_CSV = REPO_ROOT / "dictionaries" / "pali_viet_tts_dictionary.csv"


def sync_and_validate(
    content_repo: Path,
    csv_out: Path = PIPELINE_CSV,
    push_to_content: bool = False,
) -> Tuple[int, int]:
    csv_text_before = csv_out.read_text(encoding="utf-8") if csv_out.is_file() else ""
    total, subparts = build_dictionary(content_repo, csv_out)
    assert_zero_gmail_leak(csv_out.read_text(encoding="utf-8"), label=str(csv_out))

    pdict = load_pronunciation_dict(csv_out)
    cfg = load_config()
    max_chunk_chars = int(cfg["tts"].get("max_chunk_chars", 240))

    text_dir = content_repo / "public" / "assets" / "discourses" / "text"
    practice_dir = content_repo / "public" / "assets" / "practice"
    viet_files = list(sorted(text_dir.rglob("*_viet.txt"))) + list(sorted(practice_dir.rglob("*_viet.txt")))

    total_leftover = 0
    total_en_spans = []
    for vf in viet_files:
        _, applied = prepare_talk_chunks(vf.read_text(encoding="utf-8"), pdict, max_chunk_chars=max_chunk_chars)
        leftover, en_spans = validate_prepared_paragraphs(applied)
        total_leftover += leftover
        if en_spans:
            total_en_spans.extend((vf.name, span) for span in en_spans)

    if total_leftover > 0:
        raise RuntimeError(
            f"Dictionary sync failed: {total_leftover} paragraphs still contain leftover Pāli diacritics."
        )

    if push_to_content:
        dest = content_repo / "training" / "pali_viet_tts_dictionary.csv"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(csv_out, dest)

    changed = csv_text_before != csv_out.read_text(encoding="utf-8")
    print(
        f"Dictionary sync OK: {total} CSV entries ({subparts} Pāli diacritic subparts) across "
        f"{len(viet_files)} *_viet.txt transcripts (changed={changed}, en_warnings={len(total_en_spans)})."
    )
    if total_en_spans:
        print(f"Note: non-Pāli <en> spans spotted (e.g. borrowed names): {total_en_spans[:8]}", file=sys.stderr)
    return total, subparts


def main() -> int:
    parser = argparse.ArgumentParser(description="Rebuild & validate Pāli/Burmese CSV dictionary.")
    parser.add_argument("--content-repo", default=None, help="Path to theartofnoting/dhamma_content checkout")
    parser.add_argument("--output", default=str(PIPELINE_CSV), help="CSV output path")
    parser.add_argument(
        "--push-to-content",
        action="store_true",
        help="Also copy updated CSV into <content-repo>/training/pali_viet_tts_dictionary.csv",
    )
    args = parser.parse_args()

    content_repo = resolve_content_repo(args.content_repo)
    sync_and_validate(content_repo, Path(args.output).resolve(), push_to_content=args.push_to_content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
