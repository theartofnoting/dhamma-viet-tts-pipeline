"""Publish verified Vietnamese MP3s to theartofnoting/dhamma_content via Drive URL or repo PR."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import (
    assert_zero_gmail_leak,
    discover_talk_transcript,
    extract_vietnamese_paragraphs,
    load_config,
    resolve_content_repo,
)
from .qa_audio import audit_mp3_deliverable, is_subset_sidecar, load_audio_sidecar

MB = 1024 * 1024


def extract_drive_file_id(file_id_or_url: str) -> str:
    raw = file_id_or_url.strip()
    m = re.search(r"/d/([A-Za-z0-9_-]{10,})", raw) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", raw)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", raw):
        return raw
    raise ValueError(f"Could not extract Google Drive file ID from: '{file_id_or_url}'")


def build_drive_stream_url(file_id: str, template: str) -> str:
    return template.format(file_id=file_id)


def verify_drive_stream_url(url: str, timeout: int = 20) -> int:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "dhamma-viet-tts-pipeline/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
    except urllib.error.HTTPError as exc:
        if exc.code == 405:
            req_get = urllib.request.Request(
                url,
                headers={"Range": "bytes=0-1024", "User-Agent": "dhamma-viet-tts-pipeline/1.0"},
            )
            with urllib.request.urlopen(req_get, timeout=timeout) as resp2:
                status = int(resp2.status)
        else:
            raise
    if status not in (200, 206):
        raise RuntimeError(f"Expected HTTP 200/206 for Drive stream URL {url}, got {status}")
    return status


def measure_dir_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for p in root.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
    return total


def update_pipeline_state(
    content_repo: Path,
    talk_id: str,
    last_message: str,
) -> Optional[Path]:
    folder_prefix, _, raw_num = talk_id.partition(".")
    if not raw_num:
        return None
    state_map = {
        "1": "drive_pipeline_state.json",
        "2": "drive_folder_02_state.json",
        "4": "drive_folder_04_state.json",
    }
    state_filename = state_map.get(folder_prefix)
    if not state_filename:
        return None
    state_file = content_repo / "training" / state_filename
    if not state_file.is_file():
        return None
    state = json.loads(state_file.read_text(encoding="utf-8"))
    talks = state.get("talks") or {}
    entry = talks.get(raw_num)
    if not isinstance(entry, dict):
        return None

    stages = entry.setdefault("stages", {})
    stages["vietAudio"] = True
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    entry["updatedAt"] = now_iso
    entry["lastMessage"] = last_message
    state["updatedAt"] = now_iso

    serialized = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    assert_zero_gmail_leak(serialized, label=str(state_file))
    state_file.write_text(serialized, encoding="utf-8")
    return state_file


def _git_current_branch(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _ensure_on_base_branch(content_repo: Path, base_branch: str) -> None:
    """Switch content_repo cleanly back to base_branch before staging/creating a talk PR branch."""
    if _git_current_branch(content_repo) != base_branch:
        subprocess.run(["git", "-C", str(content_repo), "checkout", base_branch], check=True)


def _validate_sidecar_for_publish(
    sidecar: Optional[Dict[str, Any]],
    txt_path: Path,
    allow_subset: bool,
) -> None:
    """Block subset/sample audio and incomplete paragraph/chunk outputs from production publish."""
    if sidecar is None:
        return
    if is_subset_sidecar(sidecar) and not allow_subset:
        raise RuntimeError(
            "Refusing to publish subset/sample audio (--segments or --max-segments) to production. "
            "Synthesize the full talk or pass --allow-subset explicitly."
        )
    if allow_subset:
        return

    source_para_count = len(extract_vietnamese_paragraphs(txt_path.read_text(encoding="utf-8")))
    assembled_paras = sidecar.get("assembledParagraphs")
    if assembled_paras is not None and int(assembled_paras) != source_para_count:
        raise RuntimeError(
            f"Refusing to publish incomplete audio: assembled {assembled_paras} paragraphs != "
            f"{source_para_count} paragraphs in {txt_path.name}."
        )
    segments = sidecar.get("segments")
    if isinstance(segments, list) and len(segments) != source_para_count:
        raise RuntimeError(
            f"Refusing to publish incomplete timestamps map: {len(segments)} segments != "
            f"{source_para_count} paragraphs in {txt_path.name}."
        )
    assembled_chunks = sidecar.get("assembledChunks")
    total_chunks = sidecar.get("totalChunks")
    if assembled_chunks is not None and total_chunks is not None:
        if int(assembled_chunks) != int(total_chunks) or int(total_chunks) <= 0:
            raise RuntimeError(
                f"Refusing to publish incomplete audio chunks: {assembled_chunks}/{total_chunks}."
            )


def _copy_timestamps_sidecar(
    sidecar_path: Optional[Path],
    txt_path: Path,
    stem: str,
) -> Optional[Path]:
    """Copy <stem>_viet.timestamps.json alongside <stem>_viet.txt in dhamma_content."""
    if sidecar_path is None or not sidecar_path.is_file():
        return None
    raw = sidecar_path.read_text(encoding="utf-8")
    assert_zero_gmail_leak(raw, label=str(sidecar_path))
    dest = txt_path.parent / f"{stem}_viet.timestamps.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(raw, encoding="utf-8")
    return dest


def _has_git_remote(repo: Path, remote_name: str = "origin") -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "remote", "get-url", remote_name],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def _sync_base_branch_from_origin(content_repo: Path, base_branch: str) -> None:
    _ensure_on_base_branch(content_repo, base_branch)
    if _has_git_remote(content_repo, "origin"):
        subprocess.run(["git", "-C", str(content_repo), "fetch", "origin", base_branch], check=True)
        subprocess.run(
            ["git", "-C", str(content_repo), "pull", "--rebase", "--autostash", "origin", base_branch],
            check=True,
        )


def publish_audio(
    content_repo: Path,
    talk_id: str,
    mp3_path: Path,
    mode: str,
    drive_file_id: Optional[str] = None,
    timestamps_path: Optional[Path] = None,
    skip_qa: bool = False,
    skip_url_check: bool = False,
    allow_large_repo_file: bool = False,
    allow_subset: bool = False,
    create_pr: bool = False,
    push_to_main: bool = False,
    base_branch: str = "main",
) -> Dict[str, Any]:
    if create_pr and push_to_main:
        raise ValueError("Cannot pass both create_pr=True and push_to_main=True.")

    cfg = load_config()
    pub_cfg = cfg["publish"]
    series_folder = str(cfg.get("series_folder", "Aung Thu Kha"))
    lineage_name = str(cfg.get("lineage_name", series_folder))
    sayadaw_name = str(cfg.get("sayadaw_name", series_folder))

    if push_to_main:
        _sync_base_branch_from_origin(content_repo, base_branch)
    elif create_pr:
        _ensure_on_base_branch(content_repo, base_branch)

    txt_path = discover_talk_transcript(content_repo, talk_id, series_folder=series_folder)
    stem = txt_path.name[: -len("_viet.txt")]

    sidecar_path, sidecar = load_audio_sidecar(mp3_path, timestamps_path=timestamps_path)
    _validate_sidecar_for_publish(sidecar, txt_path=txt_path, allow_subset=allow_subset)

    if not skip_qa:
        qa_report = audit_mp3_deliverable(
            mp3_path,
            text_path=txt_path,
            qa_cfg=cfg["qa"],
            timestamps_path=sidecar_path,
            allow_subset=allow_subset,
        )
        if not qa_report["passed"]:
            raise RuntimeError(f"Audio QA failed for {mp3_path}: {qa_report['issues']}")

    series_prefix = talk_id.split(".", 1)[0] if "." in talk_id else "1"
    repo_audio_dest = (
        content_repo / "public" / "assets" / "discourses" / "audio" / series_folder / f"{series_prefix}_viet" / f"{stem}_viet.mp3"
    )
    mp3_size = mp3_path.stat().st_size
    mp3_mb = mp3_size / MB
    changed_paths: List[Path] = []

    resolved_mode = mode
    if resolved_mode == "auto":
        max_repo_mb = float(pub_cfg.get("repo_max_mp3_mb", 5.0))
        warn_mb = float(pub_cfg.get("storage_warn_mb", 750.0))
        assets_dir = content_repo / "public" / "assets"
        existing_bytes = repo_audio_dest.stat().st_size if repo_audio_dest.is_file() else 0
        sidecar_bytes = sidecar_path.stat().st_size if sidecar_path is not None and sidecar_path.is_file() else 0
        projected_mb = (measure_dir_bytes(assets_dir) - existing_bytes + mp3_size + sidecar_bytes) / MB
        resolved_mode = "repo" if (mp3_mb <= max_repo_mb and projected_mb < warn_mb) else "drive"

    if resolved_mode == "drive":
        if not drive_file_id:
            raise ValueError("--drive-file-id is required when --mode drive")
        clean_id = extract_drive_file_id(drive_file_id)
        stream_url = build_drive_stream_url(clean_id, pub_cfg["drive_download_template"])
        if not skip_url_check:
            verify_drive_stream_url(stream_url)

        archive_path = content_repo / "public" / "content" / "archive.json"
        archive = json.loads(archive_path.read_text(encoding="utf-8"))
        meta_key = f"{lineage_name}::{sayadaw_name}::{talk_id}"
        discourse_meta = archive.setdefault("discourseMeta", {})
        meta_entry = discourse_meta.get(meta_key)
        if not isinstance(meta_entry, dict):
            raise KeyError(f"Missing discourseMeta entry '{meta_key}' in {archive_path}")
        ext_urls = meta_entry.setdefault("externalAudioUrls", {})
        ext_urls["viet"] = stream_url

        archive_text = json.dumps(archive, ensure_ascii=False, indent=2) + "\n"
        assert_zero_gmail_leak(archive_text, label=str(archive_path))
        archive_path.write_text(archive_text, encoding="utf-8")
        changed_paths.append(archive_path)

        removed_temp_sample = False
        if repo_audio_dest.is_file():
            # catalog.ts prioritizes repo audio files over externalAudioUrls, so remove stale local sample
            repo_audio_dest.unlink()
            removed_temp_sample = True
            changed_paths.append(repo_audio_dest)

        timestamps_dest = _copy_timestamps_sidecar(sidecar_path, txt_path=txt_path, stem=stem)
        if timestamps_dest is not None:
            changed_paths.append(timestamps_dest)

        state_file = update_pipeline_state(
            content_repo,
            talk_id,
            f"Published full Vietnamese audio via Google Drive externalAudioUrls.viet ({mp3_mb:.2f} MB, CIT v3turbo fp32 Thái Sơn).",
        )
        if state_file is not None:
            changed_paths.append(state_file)

        publish_detail: Dict[str, Any] = {
            "mode": "drive",
            "talk_id": talk_id,
            "drive_file_id": clean_id,
            "external_audio_url": stream_url,
            "removed_temp_sample": removed_temp_sample,
        }
        if timestamps_dest is not None:
            publish_detail["timestamps_repo_path"] = str(timestamps_dest.relative_to(content_repo))
    elif resolved_mode == "repo":
        max_repo_mb = float(pub_cfg.get("repo_max_mp3_mb", 5.0))
        if mp3_mb > max_repo_mb and not allow_large_repo_file:
            raise RuntimeError(
                f"MP3 {mp3_path.name} is {mp3_mb:.2f} MB (> {max_repo_mb:.1f} MB). "
                "Use --mode drive to stay within the GitHub Pages storage budget."
            )
        assets_dir = content_repo / "public" / "assets"
        current_bytes = measure_dir_bytes(assets_dir)
        existing_bytes = repo_audio_dest.stat().st_size if repo_audio_dest.is_file() else 0
        sidecar_bytes = sidecar_path.stat().st_size if sidecar_path is not None and sidecar_path.is_file() else 0
        projected_mb = (current_bytes - existing_bytes + mp3_size + sidecar_bytes) / MB
        warn_mb = float(pub_cfg.get("storage_warn_mb", 750.0))
        if projected_mb >= warn_mb:
            raise RuntimeError(
                f"Projected public/assets size {projected_mb:.1f} MB reaches storage threshold {warn_mb:.1f} MB. "
                "Use --mode drive instead."
            )
        repo_audio_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mp3_path, repo_audio_dest)
        changed_paths.append(repo_audio_dest)

        timestamps_dest = _copy_timestamps_sidecar(sidecar_path, txt_path=txt_path, stem=stem)
        if timestamps_dest is not None:
            changed_paths.append(timestamps_dest)

        state_file = update_pipeline_state(
            content_repo,
            talk_id,
            f"Published Vietnamese audio into repository {series_prefix}_viet/ ({mp3_mb:.2f} MB, CIT v3turbo fp32 Thái Sơn).",
        )
        if state_file is not None:
            changed_paths.append(state_file)

        publish_detail = {
            "mode": "repo",
            "talk_id": talk_id,
            "repo_path": str(repo_audio_dest.relative_to(content_repo)),
            "projected_assets_mb": round(projected_mb, 2),
        }
        if timestamps_dest is not None:
            publish_detail["timestamps_repo_path"] = str(timestamps_dest.relative_to(content_repo))
    else:
        raise ValueError(f"Unsupported publish mode '{mode}'")

    if push_to_main:
        commit_sha = _commit_and_push_to_main(
            content_repo,
            talk_id,
            publish_detail,
            base_branch=base_branch,
            changed_paths=changed_paths,
        )
        publish_detail["commit_sha"] = commit_sha
        publish_detail["pushed_branch"] = base_branch
    elif create_pr:
        pr_url = _commit_push_and_open_pr(
            content_repo,
            talk_id,
            publish_detail,
            base_branch=base_branch,
            changed_paths=changed_paths,
        )
        publish_detail["pr_url"] = pr_url

    return publish_detail


def _open_pr_with_rest_api(target_repo: str, title: str, body: str, head: str, base: str, token: str) -> str:
    url = f"https://api.github.com/repos/{target_repo}/pulls"
    payload = json.dumps({"title": title, "body": body, "head": head, "base": base}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "dhamma-viet-tts-pipeline/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return str(data["html_url"])


def _git_is_tracked(repo: Path, rel_path: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--error-unmatch", "--", rel_path],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def _stage_changed_paths(content_repo: Path, changed_paths: Optional[List[Path]]) -> None:
    if changed_paths:
        rel_paths: List[str] = []
        seen = set()
        resolved_repo = content_repo.resolve()
        for p in changed_paths:
            resolved_p = p.resolve()
            rel = str(resolved_p.relative_to(resolved_repo))
            if rel in seen:
                continue
            if resolved_p.exists() or _git_is_tracked(content_repo, rel):
                seen.add(rel)
                rel_paths.append(rel)
        if rel_paths:
            subprocess.run(
                ["git", "-C", str(content_repo), "add", "-A", "--", *rel_paths],
                check=True,
            )
    else:
        subprocess.run(
            [
                "git",
                "-C",
                str(content_repo),
                "add",
                "-A",
                "--",
                ".",
                ":!training/pali_viet_tts_dictionary.csv",
            ],
            check=True,
        )


def _git_push_ref(content_repo: Path, target_branch: str, set_upstream: bool = False) -> None:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    origin_url = subprocess.run(
        ["git", "-C", str(content_repo), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    cmd = ["git", "-C", str(content_repo), "push"]
    if set_upstream:
        cmd.append("-u")
    if token and origin_url.startswith("https://github.com/"):
        auth_url = origin_url.replace("https://github.com/", f"https://x-access-token:{token}@github.com/")
        cmd.extend([auth_url, f"HEAD:{target_branch}"])
    else:
        cmd.extend(["origin", f"HEAD:{target_branch}"])

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        err_text = (proc.stderr or proc.stdout or "git push failed").strip()
        if token:
            err_text = err_text.replace(token, "***")
        raise RuntimeError(f"Git push to '{target_branch}' failed: {err_text}")


def _commit_and_push_to_main(
    content_repo: Path,
    talk_id: str,
    detail: Dict[str, Any],
    base_branch: str = "main",
    changed_paths: Optional[List[Path]] = None,
) -> str:
    _ensure_on_base_branch(content_repo, base_branch)
    _stage_changed_paths(content_repo, changed_paths)

    staged = subprocess.run(
        ["git", "-C", str(content_repo), "diff", "--cached", "--quiet"],
    )
    if staged.returncode == 0:
        return subprocess.run(
            ["git", "-C", str(content_repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    msg = f"feat(audio): publish Vietnamese TTS for talk {talk_id} ({detail['mode']})"
    assert_zero_gmail_leak(msg, label="commit message")
    subprocess.run(["git", "-C", str(content_repo), "commit", "-m", msg], check=True)

    try:
        _git_push_ref(content_repo, base_branch, set_upstream=False)
    except RuntimeError:
        if _has_git_remote(content_repo, "origin"):
            subprocess.run(
                ["git", "-C", str(content_repo), "pull", "--rebase", "--autostash", "origin", base_branch],
                check=True,
            )
            _git_push_ref(content_repo, base_branch, set_upstream=False)
        else:
            raise

    return subprocess.run(
        ["git", "-C", str(content_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _commit_push_and_open_pr(
    content_repo: Path,
    talk_id: str,
    detail: Dict[str, Any],
    base_branch: str = "main",
    changed_paths: Optional[List[Path]] = None,
) -> str:
    branch_name = f"feat/viet-tts-{talk_id.replace('.', '-')}"
    _ensure_on_base_branch(content_repo, base_branch)
    subprocess.run(
        ["git", "-C", str(content_repo), "checkout", "-B", branch_name, base_branch],
        check=True,
    )
    try:
        _stage_changed_paths(content_repo, changed_paths)

        msg = f"feat(audio): publish Vietnamese TTS for talk {talk_id} ({detail['mode']})"
        assert_zero_gmail_leak(msg, label="commit message")
        subprocess.run(["git", "-C", str(content_repo), "commit", "-m", msg], check=True)

        _git_push_ref(content_repo, branch_name, set_upstream=True)

        title = f"feat(audio): publish Vietnamese TTS for talk {talk_id}"
        body = (
            f"Automated Vietnamese Dhamma TTS release via `dhamma-viet-tts-pipeline`.\n\n"
            f"- Talk: `{talk_id}`\n"
            f"- Mode: `{detail['mode']}`\n"
            f"- Details: `{json.dumps(detail, ensure_ascii=False)}`\n"
        )
        assert_zero_gmail_leak(body, label="PR description")

        token = os.environ.get("GITHUB_TOKEN", "").strip()
        gh_bin = shutil.which("gh")
        if gh_bin and not token:
            proc = subprocess.run(
                [gh_bin, "pr", "create", "--base", base_branch, "--head", branch_name, "--title", title, "--body", body],
                cwd=str(content_repo),
                capture_output=True,
                text=True,
                check=True,
            )
            return proc.stdout.strip().splitlines()[-1]

        target_repo = str(load_config().get("target_repo", "theartofnoting/dhamma_content"))
        if token:
            return _open_pr_with_rest_api(target_repo, title, body, branch_name, base_branch, token)
        raise RuntimeError("Neither GITHUB_TOKEN nor authenticated `gh` CLI is available to open a Pull Request.")
    finally:
        subprocess.run(["git", "-C", str(content_repo), "checkout", base_branch], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish verified Vietnamese audio to dhamma_content via PR or main.")
    parser.add_argument("--content-repo", default=None, help="Path to theartofnoting/dhamma_content")
    parser.add_argument("--talk", required=True, help="Talk ID (e.g. 1.001, 1.004)")
    parser.add_argument("--mp3", required=True, help="Path to QA-verified Vietnamese MP3")
    parser.add_argument("--timestamps", default=None, help="Optional path to <stem>_viet.timestamps.json sidecar")
    parser.add_argument("--mode", choices=["auto", "drive", "repo"], required=True)
    parser.add_argument("--drive-file-id", default=None, help="Google Drive file ID or sharing URL (for --mode drive)")
    parser.add_argument("--skip-qa", action="store_true")
    parser.add_argument("--skip-url-check", action="store_true")
    parser.add_argument("--allow-large-repo-file", action="store_true")
    parser.add_argument(
        "--allow-subset",
        action="store_true",
        help="Explicitly allow publishing a subset/sample MP3 created with --segments or --max-segments",
    )
    parser.add_argument("--create-pr", action="store_true")
    parser.add_argument("--push-to-main", action="store_true")
    parser.add_argument("--base-branch", default="main")
    args = parser.parse_args()

    result = publish_audio(
        content_repo=resolve_content_repo(args.content_repo),
        talk_id=args.talk.strip(),
        mp3_path=Path(args.mp3).resolve(),
        mode=args.mode,
        drive_file_id=args.drive_file_id,
        timestamps_path=Path(args.timestamps).resolve() if args.timestamps else None,
        skip_qa=args.skip_qa,
        skip_url_check=args.skip_url_check,
        allow_large_repo_file=args.allow_large_repo_file,
        allow_subset=args.allow_subset,
        create_pr=args.create_pr,
        push_to_main=args.push_to_main,
        base_branch=args.base_branch,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
