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
from typing import Any, Dict, Optional

from .common import assert_zero_gmail_leak, discover_talk_transcript, load_config, resolve_content_repo
from .qa_audio import audit_mp3_deliverable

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
            req_get = urllib.request.Request(url, headers={"Range": "bytes=0-1024", "User-Agent": "dhamma-viet-tts-pipeline/1.0"})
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
    state_file = (
        content_repo / "training" / ("drive_folder_02_state.json" if folder_prefix == "2" else "drive_pipeline_state.json")
    )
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


def publish_audio(
    content_repo: Path,
    talk_id: str,
    mp3_path: Path,
    mode: str,
    drive_file_id: Optional[str] = None,
    skip_qa: bool = False,
    skip_url_check: bool = False,
    allow_large_repo_file: bool = False,
    create_pr: bool = False,
    base_branch: str = "main",
) -> Dict[str, Any]:
    cfg = load_config()
    pub_cfg = cfg["publish"]
    series_folder = str(cfg.get("series_folder", "Aung Thu Kha"))
    lineage_name = str(cfg.get("lineage_name", series_folder))
    sayadaw_name = str(cfg.get("sayadaw_name", series_folder))

    txt_path = discover_talk_transcript(content_repo, talk_id, series_folder=series_folder)
    stem = txt_path.name[: -len("_viet.txt")]

    if not skip_qa:
        qa_report = audit_mp3_deliverable(mp3_path, text_path=txt_path, qa_cfg=cfg["qa"])
        if not qa_report["passed"]:
            raise RuntimeError(f"Audio QA failed for {mp3_path}: {qa_report['issues']}")

    series_prefix = talk_id.split(".", 1)[0] if "." in talk_id else "1"
    repo_audio_dest = (
        content_repo / "public" / "assets" / "discourses" / "audio" / series_folder / f"{series_prefix}_viet" / f"{stem}_viet.mp3"
    )
    mp3_size = mp3_path.stat().st_size
    mp3_mb = mp3_size / MB

    if mode == "drive":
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

        removed_temp_sample = False
        if repo_audio_dest.is_file():
            # catalog.ts prioritizes repo audio files over externalAudioUrls, so remove stale local sample
            repo_audio_dest.unlink()
            removed_temp_sample = True

        update_pipeline_state(
            content_repo,
            talk_id,
            f"Published full Vietnamese audio via Google Drive externalAudioUrls.viet ({mp3_mb:.2f} MB, CIT v3turbo fp32 Thái Sơn).",
        )
        publish_detail = {
            "mode": "drive",
            "talk_id": talk_id,
            "drive_file_id": clean_id,
            "external_audio_url": stream_url,
            "removed_temp_sample": removed_temp_sample,
        }
    elif mode == "repo":
        max_repo_mb = float(pub_cfg.get("repo_max_mp3_mb", 5.0))
        if mp3_mb > max_repo_mb and not allow_large_repo_file:
            raise RuntimeError(
                f"MP3 {mp3_path.name} is {mp3_mb:.2f} MB (> {max_repo_mb:.1f} MB). "
                "Use --mode drive to stay within the GitHub Pages storage budget."
            )
        assets_dir = content_repo / "public" / "assets"
        current_bytes = measure_dir_bytes(assets_dir)
        existing_bytes = repo_audio_dest.stat().st_size if repo_audio_dest.is_file() else 0
        projected_mb = (current_bytes - existing_bytes + mp3_size) / MB
        warn_mb = float(pub_cfg.get("storage_warn_mb", 750.0))
        if projected_mb >= warn_mb:
            raise RuntimeError(
                f"Projected public/assets size {projected_mb:.1f} MB reaches storage threshold {warn_mb:.1f} MB. "
                "Use --mode drive instead."
            )
        repo_audio_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mp3_path, repo_audio_dest)
        update_pipeline_state(
            content_repo,
            talk_id,
            f"Published Vietnamese audio into repository 1_viet/ ({mp3_mb:.2f} MB, CIT v3turbo fp32 Thái Sơn).",
        )
        publish_detail = {
            "mode": "repo",
            "talk_id": talk_id,
            "repo_path": str(repo_audio_dest.relative_to(content_repo)),
            "projected_assets_mb": round(projected_mb, 2),
        }
    else:
        raise ValueError(f"Unsupported publish mode '{mode}'")

    if create_pr:
        pr_url = _commit_push_and_open_pr(content_repo, talk_id, publish_detail, base_branch=base_branch)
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


def _commit_push_and_open_pr(
    content_repo: Path,
    talk_id: str,
    detail: Dict[str, Any],
    base_branch: str = "main",
) -> str:
    branch_name = f"feat/viet-tts-{talk_id.replace('.', '-')}"
    subprocess.run(["git", "-C", str(content_repo), "checkout", "-B", branch_name], check=True)
    subprocess.run(["git", "-C", str(content_repo), "add", "-A"], check=True)
    msg = f"feat(audio): publish Vietnamese TTS for talk {talk_id} ({detail['mode']})"
    assert_zero_gmail_leak(msg, label="commit message")
    subprocess.run(["git", "-C", str(content_repo), "commit", "-m", msg], check=True)

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        origin_url = subprocess.run(
            ["git", "-C", str(content_repo), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if origin_url.startswith("https://github.com/"):
            auth_url = origin_url.replace("https://github.com/", f"https://x-access-token:{token}@github.com/")
            subprocess.run(["git", "-C", str(content_repo), "push", "-u", auth_url, f"HEAD:{branch_name}"], check=True)
        else:
            subprocess.run(["git", "-C", str(content_repo), "push", "-u", "origin", branch_name], check=True)
    else:
        subprocess.run(["git", "-C", str(content_repo), "push", "-u", "origin", branch_name], check=True)

    title = f"feat(audio): publish Vietnamese TTS for talk {talk_id}"
    body = (
        f"Automated Vietnamese Dhamma TTS release via `dhamma-viet-tts-pipeline`.\n\n"
        f"- Talk: `{talk_id}`\n"
        f"- Mode: `{detail['mode']}`\n"
        f"- Details: `{json.dumps(detail, ensure_ascii=False)}`\n"
    )
    assert_zero_gmail_leak(body, label="PR description")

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


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish verified Vietnamese audio to dhamma_content via PR.")
    parser.add_argument("--content-repo", default=None, help="Path to theartofnoting/dhamma_content")
    parser.add_argument("--talk", required=True, help="Talk ID (e.g. 1.001, 1.004)")
    parser.add_argument("--mp3", required=True, help="Path to QA-verified Vietnamese MP3")
    parser.add_argument("--mode", choices=["drive", "repo"], required=True)
    parser.add_argument("--drive-file-id", default=None, help="Google Drive file ID or sharing URL (for --mode drive)")
    parser.add_argument("--skip-qa", action="store_true")
    parser.add_argument("--skip-url-check", action="store_true")
    parser.add_argument("--allow-large-repo-file", action="store_true")
    parser.add_argument("--create-pr", action="store_true")
    parser.add_argument("--base-branch", default="main")
    args = parser.parse_args()

    result = publish_audio(
        content_repo=resolve_content_repo(args.content_repo),
        talk_id=args.talk.strip(),
        mp3_path=Path(args.mp3).resolve(),
        mode=args.mode,
        drive_file_id=args.drive_file_id,
        skip_qa=args.skip_qa,
        skip_url_check=args.skip_url_check,
        allow_large_repo_file=args.allow_large_repo_file,
        create_pr=args.create_pr,
        base_branch=args.base_branch,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
