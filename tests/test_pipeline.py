#!/usr/bin/env python3
"""Unit tests for dhamma-viet-tts-pipeline (zero GPU / network required)."""

from __future__ import annotations

import array
import ast
import copy
import json
import math
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ModuleNotFoundError:
    np = None  # type: ignore[assignment]

from pipeline.cit_tts_engine import (
    audit_audio_chunk,
    chunk_cache_key,
    compute_synthesis_content_hash,
    synthesize_talk,
)
from pipeline.common import (
    REPO_ROOT,
    assert_zero_gmail_leak,
    load_config,
    parse_segment_spec,
    split_paragraph_for_tts,
    timestamps_path_for_mp3,
)
from pipeline.publish_to_github import extract_drive_file_id, publish_audio
from pipeline.qa_audio import audit_mp3_deliverable


def _make_tone(sec: float, sr: int = 24000, amp: float = 0.25):
    n = int(sec * sr)
    if np is not None:
        t = np.arange(n, dtype=np.float32) / sr
        return (amp * np.sin(2.0 * math.pi * 220.0 * t)).astype(np.float32)
    factor = 2.0 * math.pi * 220.0 / sr
    return array.array("f", (amp * math.sin(factor * i) for i in range(n)))


def _make_zeros(n: int):
    if np is not None:
        return np.zeros(n, dtype=np.float32)
    return array.array("f", [0.0] * n)


def _concat_waves(*parts):
    if np is not None:
        return np.concatenate(parts)
    out = array.array("f")
    for p in parts:
        out.extend(p)
    return out


class _IdentityDict:
    def apply(self, text: str) -> str:
        return text


class _FakeTTS:
    """Deterministic fake TTS emitting clean sine audio proportional to text length (~0.08s/char)."""

    def __init__(self, sample_rate: int = 24000, sec_per_char: float = 0.08, min_sec: float = 0.8) -> None:
        self.sample_rate = sample_rate
        self.backend = "onnx"
        self.sec_per_char = sec_per_char
        self.min_sec = min_sec
        self.calls: list[str] = []

    def infer(self, text: str, **kwargs):
        self.calls.append(text)
        dur = max(self.min_sec, len(text) * self.sec_per_char)
        return _make_tone(dur, sr=self.sample_rate, amp=0.25)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


class TestTextChunkingAndValidation(unittest.TestCase):
    def test_split_paragraph_for_tts_preserves_all_words_without_truncation(self) -> None:
        long_para = (
            "Đức Thế Tôn giảng dạy rằng hành giả cần giữ giới thanh tịnh trước hết, "
            "nhờ giới thanh tịnh mà tâm định tĩnh vững vàng. "
            "Khi tâm đã định tĩnh, tuệ quán Vipassanā sẽ tự nhiên phát sinh để thấy rõ vô thường, khổ, vô ngã; "
            "nhưng nếu thiếu chánh niệm liên tục trong từng hơi thở vào ra thì phiền não vẫn dễ xen vào, "
            "do đó phải tinh tấn ghi nhận danh sắc (nāma-rūpa) không gián đoạn từng giây phút."
        )
        chunks = split_paragraph_for_tts(long_para, max_chars=140)
        self.assertGreater(len(chunks), 2)
        for ch in chunks:
            self.assertLessEqual(len(ch), 140)
        reconstructed = " ".join(chunks)
        self.assertEqual(reconstructed.split(), long_para.split())

    def test_parse_segment_spec(self) -> None:
        self.assertEqual(parse_segment_spec("0,82-85,84", 100), [0, 82, 83, 84, 85])
        with self.assertRaises(ValueError):
            parse_segment_spec("88-82", 100)
        with self.assertRaises(ValueError):
            parse_segment_spec("100", 100)

    def test_chunk_cache_key_deterministic_and_sensitive(self) -> None:
        k1 = chunk_cache_key("v3turbo", "onnx", "fp32", "Thái Sơn", "Nam mô Bổn Sư")
        k2 = chunk_cache_key("v3turbo", "onnx", "fp32", "Thái Sơn", "Nam mô Bổn Sư")
        k3 = chunk_cache_key("v3turbo", "onnx", "fp32", "Đức Trí", "Nam mô Bổn Sư")
        k4 = chunk_cache_key("v3turbo", "onnx", "fp32", "Thái Sơn", "Nam mô Bổn Sư!")
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)
        self.assertNotEqual(k1, k4)

    def test_synthesis_content_hash_detects_text_and_config_changes(self) -> None:
        base = compute_synthesis_content_hash(["Đoạn một.", "Đoạn hai."], "Thái Sơn", "v3turbo", "fp32", "64k", None)
        same = compute_synthesis_content_hash(["Đoạn một.", "Đoạn hai."], "Thái Sơn", "v3turbo", "fp32", "64k", None)
        edited = compute_synthesis_content_hash(["Đoạn một đã sửa.", "Đoạn hai."], "Thái Sơn", "v3turbo", "fp32", "64k", None)
        diff_voice = compute_synthesis_content_hash(["Đoạn một.", "Đoạn hai."], "Đức Trí", "v3turbo", "fp32", "64k", None)
        subset = compute_synthesis_content_hash(["Đoạn một.", "Đoạn hai."], "Thái Sơn", "v3turbo", "fp32", "64k", "0-1")
        self.assertEqual(base, same)
        self.assertNotEqual(base, edited)
        self.assertNotEqual(base, diff_voice)
        self.assertNotEqual(base, subset)

    def test_assert_zero_gmail_leak(self) -> None:
        assert_zero_gmail_leak("Clean Dhamma talk transcript without emails.", "ok_sample")
        with self.assertRaises(ValueError):
            assert_zero_gmail_leak("Contact user at hidden.person" + "@gmail.com", "bad_sample")


class TestAcousticChunkQA(unittest.TestCase):
    def test_config_thresholds_are_tightened(self) -> None:
        cfg = load_config()
        qa = cfg["qa"]
        self.assertAlmostEqual(float(qa["min_sec_per_char"]), 0.048, places=4)
        self.assertEqual(int(qa["min_chars_for_truncation_check"]), 25)

    def test_audit_passes_valid_speech_wave(self) -> None:
        wav = _make_tone(2.5)
        ok, reason = audit_audio_chunk(wav, 24000, "Đây là một câu kiểm thử phát âm chuẩn xác.")
        self.assertTrue(ok, reason)

    def test_audit_rejects_empty_and_quiet_audio(self) -> None:
        ok_empty, _ = audit_audio_chunk(_make_zeros(0), 24000, "Xin chào")
        self.assertFalse(ok_empty)
        quiet = _make_tone(1.5, amp=0.001)
        ok_quiet, _ = audit_audio_chunk(quiet, 24000, "Xin chào")
        self.assertFalse(ok_quiet)

    def test_audit_rejects_internal_dead_silence_gap_over_limit(self) -> None:
        sr = 24000
        part1 = _make_tone(0.8, sr=sr, amp=0.25)
        dead_gap = _make_zeros(int(2.8 * sr))
        part2 = _make_tone(0.8, sr=sr, amp=0.25)
        combined = _concat_waves(part1, dead_gap, part2)
        ok, reason = audit_audio_chunk(combined, sr, "Đoạn văn kiểm tra khoảng lặng chết bên trong âm thanh.")
        self.assertFalse(ok)
        self.assertIn("silence", reason.lower())

    def test_audit_rejects_babble_and_tightened_truncation(self) -> None:
        # Runaway loop (45s for 20 chars)
        ok_babble, reason_b = audit_audio_chunk(_make_tone(45.0), 24000, "Ngắn gọn mười chữ.")
        self.assertFalse(ok_babble)
        self.assertIn("loop", reason_b.lower())

        # Truncated output (0.8s for 120 chars)
        long_text = "A" * 120
        ok_trunc, reason_t = audit_audio_chunk(_make_tone(0.8), 24000, long_text)
        self.assertFalse(ok_trunc)
        self.assertIn("truncated", reason_t.lower())

        # Short truncated output (1.0s for 30 chars; 30 * 0.048 = 1.44s -> caught by min_chars=25, min_sec_per_char=0.048)
        short_text = "Đoạn kiểm thử ngắn ba mươi chữ."
        self.assertGreaterEqual(len(short_text), 25)
        ok_short, reason_s = audit_audio_chunk(_make_tone(1.0), 24000, short_text)
        self.assertFalse(ok_short)
        self.assertIn("truncated", reason_s.lower())


class TestSynthesisHashSkipAndTimestamps(unittest.TestCase):
    def _make_talk_repo(self, root: Path, transcript: str) -> Path:
        text_dir = root / "public" / "assets" / "discourses" / "text" / "Aung Thu Kha"
        text_dir.mkdir(parents=True, exist_ok=True)
        txt_path = text_dir / "1.004_Test_Talk_viet.txt"
        txt_path.write_text(transcript, encoding="utf-8")
        return txt_path

    def test_hash_skip_rebuilds_on_text_edit_and_rejects_old_sample(self) -> None:
        transcript_v1 = (
            "Title (English): Discourse 1.004\n"
            "Title (Vietnamese): Bài pháp thoại một chấm không không bốn về chánh niệm\n"
            "[00:00] Kính chào quý thiền sinh đang tu tập tinh tấn trong khóa thiền hôm nay.\n"
            "[02:15] Khi hành giả ghi nhận rõ ràng từng hơi thở thì tâm trở nên an tĩnh vững vàng.\n"
            "[10:00] Lành thay! Lành thay! Lành thay!\n"
        )
        transcript_v2 = transcript_v1.replace(
            "tâm trở nên an tĩnh vững vàng.",
            "tâm trở nên sáng suốt và định tĩnh hơn nhiều.",
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "content"
            out_dir = tmp_path / "outputs"
            cache_dir = tmp_path / "cache"
            txt_path = self._make_talk_repo(repo, transcript_v1)

            cfg = copy.deepcopy(load_config())
            cfg["tts"]["max_chunk_chars"] = 120
            tts = _FakeTTS(sample_rate=24000, sec_per_char=0.08)

            with mock.patch("pipeline.cit_tts_engine.validate_prepared_paragraphs", return_value=(0, [])):
                # 1) Initial full synthesis
                mp3_path = synthesize_talk(
                    talk_id="1.004",
                    content_repo=repo,
                    tts=tts,
                    pdict=_IdentityDict(),
                    cfg=cfg,
                    output_dir=out_dir,
                    cache_dir=cache_dir,
                )
                self.assertTrue(mp3_path.is_file())
                ts_path = timestamps_path_for_mp3(mp3_path)
                self.assertTrue(ts_path.is_file())
                first_calls = len(tts.calls)
                self.assertEqual(first_calls, 4)

                ts_v1 = json.loads(ts_path.read_text(encoding="utf-8"))
                self.assertTrue(ts_v1["qaPassed"])
                self.assertFalse(ts_v1["isSubset"])
                self.assertEqual(ts_v1["assembledParagraphs"], 4)
                self.assertEqual(ts_v1["totalSourceParagraphs"], 4)

                # 2) Repeat run with unchanged transcript -> MUST SKIP (0 new infer calls)
                tts.calls.clear()
                synthesize_talk(
                    talk_id="1.004",
                    content_repo=repo,
                    tts=tts,
                    pdict=_IdentityDict(),
                    cfg=cfg,
                    output_dir=out_dir,
                    cache_dir=cache_dir,
                )
                self.assertEqual(len(tts.calls), 0)

                # 3) Edit transcript -> hash changes -> MUST REBUILD using chunk cache (only 1 changed chunk inferred)
                txt_path.write_text(transcript_v2, encoding="utf-8")
                synthesize_talk(
                    talk_id="1.004",
                    content_repo=repo,
                    tts=tts,
                    pdict=_IdentityDict(),
                    cfg=cfg,
                    output_dir=out_dir,
                    cache_dir=cache_dir,
                )
                self.assertEqual(len(tts.calls), 1)
                ts_v2 = json.loads(ts_path.read_text(encoding="utf-8"))
                self.assertNotEqual(ts_v1["contentHash"], ts_v2["contentHash"])
                self.assertTrue(ts_v2["qaPassed"])

                # 4) Old sample/subset file sitting at output path -> MUST NOT SKIP when running full talk
                sample_mp3 = synthesize_talk(
                    talk_id="1.004",
                    content_repo=repo,
                    tts=tts,
                    pdict=_IdentityDict(),
                    cfg=cfg,
                    output_path=mp3_path,
                    cache_dir=cache_dir,
                    segments_spec="1",
                    force=True,
                )
                sample_ts = json.loads(timestamps_path_for_mp3(sample_mp3).read_text(encoding="utf-8"))
                self.assertTrue(sample_ts["isSubset"])
                self.assertEqual(sample_ts["assembledParagraphs"], 1)

                # Now run full talk without --force: must rebuild full 4 paragraphs instead of skipping sample
                synthesize_talk(
                    talk_id="1.004",
                    content_repo=repo,
                    tts=tts,
                    pdict=_IdentityDict(),
                    cfg=cfg,
                    output_dir=out_dir,
                    cache_dir=cache_dir,
                    force=False,
                )
                rebuilt_ts = json.loads(ts_path.read_text(encoding="utf-8"))
                self.assertFalse(rebuilt_ts["isSubset"])
                self.assertEqual(rebuilt_ts["assembledParagraphs"], 4)
                self.assertEqual(rebuilt_ts["totalSourceParagraphs"], 4)

    def test_timestamps_json_matches_exact_wav_duration_and_original_markers(self) -> None:
        transcript = (
            "[00:00] Đoạn mở đầu trình bày nền tảng giới định tuệ trong truyền thống thiền minh sát. "
            "Hành giả cần quan sát thân tâm liên tục không gián đoạn trong mọi tư thế đi đứng nằm ngồi.\n"
            "[03:30] Đoạn thứ hai giải thích rõ cách ghi nhận cảm thọ lạc khổ và xả một cách khách quan.\n"
            "[10:00] Đoạn kết thúc nhắc nhở giữ gìn chánh niệm thường trực trong từng hơi thở hằng ngày.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "content"
            out_dir = tmp_path / "outputs"
            cache_dir = tmp_path / "cache"
            txt_path = self._make_talk_repo(repo, transcript)

            cfg = copy.deepcopy(load_config())
            cfg["tts"]["max_chunk_chars"] = 95  # Force paragraph 0 into 2 chunks to verify sentence pause accounting
            cfg["tts"]["paragraph_pause_ms"] = 500
            cfg["tts"]["sentence_pause_ms"] = 200
            tts = _FakeTTS(sample_rate=24000, sec_per_char=0.08)

            with mock.patch("pipeline.cit_tts_engine.validate_prepared_paragraphs", return_value=(0, [])):
                mp3_path = synthesize_talk(
                    talk_id="1.004",
                    content_repo=repo,
                    tts=tts,
                    pdict=_IdentityDict(),
                    cfg=cfg,
                    output_dir=out_dir,
                    cache_dir=cache_dir,
                )

            ts_data = json.loads(timestamps_path_for_mp3(mp3_path).read_text(encoding="utf-8"))
            segs = ts_data["segments"]
            self.assertEqual(len(segs), 3)
            self.assertEqual([s["paragraphIndex"] for s in segs], [0, 1, 2])
            self.assertEqual([s["originalTimestamp"] for s in segs], ["00:00", "03:30", "10:00"])
            self.assertEqual([s["originalTimestampSec"] for s in segs], [0.0, 210.0, 600.0])
            self.assertGreaterEqual(segs[0]["chunkCount"], 2)

            # Verify contiguous sample-accurate timeline with exact 0.5s paragraph pauses
            self.assertEqual(segs[0]["startSec"], 0.0)
            for i in range(len(segs)):
                self.assertGreater(segs[i]["endSec"], segs[i]["startSec"])
                self.assertAlmostEqual(
                    segs[i]["endSec"] - segs[i]["startSec"],
                    segs[i]["durationSec"],
                    places=2,
                )
            self.assertAlmostEqual(segs[1]["startSec"] - segs[0]["endSec"], 0.5, places=3)
            self.assertAlmostEqual(segs[2]["startSec"] - segs[1]["endSec"], 0.5, places=3)
            self.assertEqual(segs[-1]["pauseAfterSec"], 0.0)
            self.assertAlmostEqual(segs[-1]["endSec"], ts_data["durationSec"], places=3)

            # Verify ffprobe MP3 duration aligns with timestamps.json WAV duration
            qa = audit_mp3_deliverable(mp3_path, text_path=txt_path, qa_cfg=cfg["qa"])
            self.assertTrue(qa["passed"], qa["issues"])
            self.assertAlmostEqual(qa["audio"]["duration_sec"], ts_data["durationSec"], delta=0.5)

    def test_qa_and_publish_block_truncated_and_subset_deliverables(self) -> None:
        long_transcript = "\n".join(
            f"[0{i}:00] Đây là đoạn pháp thoại số {i} giải thích chi tiết về thực hành chánh niệm và tỉnh giác."
            for i in range(1, 7)
        ) + "\n"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "content"
            out_dir = tmp_path / "outputs"
            cache_dir = tmp_path / "cache"
            txt_path = self._make_talk_repo(repo, long_transcript)

            # Also add minimal archive.json and state for publish_audio test
            (repo / "public" / "content").mkdir(parents=True, exist_ok=True)
            (repo / "public" / "content" / "archive.json").write_text(
                json.dumps(
                    {
                        "discourseMeta": {
                            "Aung Thu Kha::Aung Thu Kha::1.004": {
                                "number": "1.004",
                                "externalAudioUrls": {},
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            cfg = copy.deepcopy(load_config())
            tts = _FakeTTS(sample_rate=24000, sec_per_char=0.08)

            with mock.patch("pipeline.cit_tts_engine.validate_prepared_paragraphs", return_value=(0, [])):
                subset_mp3 = synthesize_talk(
                    talk_id="1.004",
                    content_repo=repo,
                    tts=tts,
                    pdict=_IdentityDict(),
                    cfg=cfg,
                    output_dir=out_dir,
                    cache_dir=cache_dir,
                    segments_spec="0",
                )

            # Full-talk QA MUST reject the subset MP3 (both for isSubset, paragraph count, and truncation ratio)
            qa_report = audit_mp3_deliverable(subset_mp3, text_path=txt_path, qa_cfg=cfg["qa"])
            self.assertFalse(qa_report["passed"])
            joined = " | ".join(qa_report["issues"]).lower()
            self.assertIn("subset", joined)
            self.assertIn("truncation", joined)
            self.assertIn("paragraph", joined)

            # publish_audio MUST refuse to publish subset MP3 even if skip_qa=True unless allow_subset=True
            with self.assertRaises(RuntimeError) as ctx:
                publish_audio(
                    content_repo=repo,
                    talk_id="1.004",
                    mp3_path=subset_mp3,
                    mode="drive",
                    drive_file_id="1AbCdEfGhIjKlMnOpQr",
                    skip_qa=True,
                    skip_url_check=True,
                    create_pr=False,
                )
            self.assertIn("subset", str(ctx.exception).lower())

            # With explicit allow_subset=True, publish_audio succeeds
            res = publish_audio(
                content_repo=repo,
                talk_id="1.004",
                mp3_path=subset_mp3,
                mode="drive",
                drive_file_id="1AbCdEfGhIjKlMnOpQr",
                skip_qa=True,
                skip_url_check=True,
                allow_subset=True,
                create_pr=False,
            )
            self.assertEqual(res["talk_id"], "1.004")


class TestPublishingWorkflow(unittest.TestCase):
    def _make_mock_content_repo(
        self,
        root: Path,
        assets_extra_bytes: int = 0,
        include_talk_1002: bool = False,
    ) -> tuple[Path, Path]:
        text_dir = root / "public" / "assets" / "discourses" / "text" / "Aung Thu Kha"
        audio_dir = root / "public" / "assets" / "discourses" / "audio" / "Aung Thu Kha" / "1_viet"
        content_dir = root / "public" / "content"
        training_dir = root / "training"
        text_dir.mkdir(parents=True, exist_ok=True)
        audio_dir.mkdir(parents=True, exist_ok=True)
        content_dir.mkdir(parents=True, exist_ok=True)
        training_dir.mkdir(parents=True, exist_ok=True)

        (text_dir / "1.001_Dhamma_Talk_viet.txt").write_text(
            "Số 1.001. Test Talk\n[00:00] Nội dung kiểm thử bài một.\n", encoding="utf-8"
        )
        stale_sample = audio_dir / "1.001_Dhamma_Talk_viet.mp3"
        stale_sample.write_bytes(b"FAKE_SAMPLE_BYTES_1001")

        discourse_meta = {
            "Aung Thu Kha::Aung Thu Kha::1.001": {
                "number": "1.001",
                "externalAudioUrls": {
                    "burm": "https://drive.usercontent.google.com/download?id=BURM12345678&export=download&confirm=t"
                },
            }
        }
        talks_state = {
            "001": {
                "number": "001",
                "stages": {"vietTxt": True, "vietAudio": False},
                "updatedAt": "2026-01-01T00:00:00.000Z",
                "lastMessage": "Pending",
            }
        }

        if include_talk_1002:
            (text_dir / "1.002_Second_Talk_viet.txt").write_text(
                "Số 1.002. Second Talk\n[00:00] Nội dung kiểm thử bài hai.\n", encoding="utf-8"
            )
            (audio_dir / "1.002_Second_Talk_viet.mp3").write_bytes(b"FAKE_SAMPLE_BYTES_1002")
            discourse_meta["Aung Thu Kha::Aung Thu Kha::1.002"] = {
                "number": "1.002",
                "externalAudioUrls": {
                    "burm": "https://drive.usercontent.google.com/download?id=BURM87654321&export=download&confirm=t"
                },
            }
            talks_state["002"] = {
                "number": "002",
                "stages": {"vietTxt": True, "vietAudio": False},
                "updatedAt": "2026-01-01T00:00:00.000Z",
                "lastMessage": "Pending",
            }

        if assets_extra_bytes > 0:
            filler = root / "public" / "assets" / "filler.bin"
            filler.write_bytes(b"\x00")
            os.truncate(filler, assets_extra_bytes)

        archive = {"discourseMeta": discourse_meta}
        (content_dir / "archive.json").write_text(json.dumps(archive, indent=2), encoding="utf-8")

        state = {"folderCode": "01", "talks": talks_state}
        (training_dir / "drive_pipeline_state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
        (training_dir / "pali_viet_tts_dictionary.csv").write_text(
            "Từ gốc,Cách đọc,Phân biệt hoa thường\nDhamma,đăm ma,không\n", encoding="utf-8"
        )
        return stale_sample, root

    def _make_full_sidecar(self, mp3_path: Path, talk_id: str, para_count: int = 2) -> Path:
        ts_path = timestamps_path_for_mp3(mp3_path)
        payload = {
            "schemaVersion": 1,
            "talkId": talk_id,
            "contentHash": "a" * 64,
            "isSubset": False,
            "segmentsSpec": None,
            "maxSegments": None,
            "totalSourceParagraphs": para_count,
            "expectedParagraphs": para_count,
            "assembledParagraphs": para_count,
            "totalChunks": para_count,
            "assembledChunks": para_count,
            "durationSec": 12.5,
            "qaPassed": True,
            "segments": [
                {
                    "paragraphIndex": i,
                    "originalTimestamp": None if i == 0 else "00:00",
                    "originalTimestampSec": None if i == 0 else 0.0,
                    "startSec": float(i * 6),
                    "endSec": float(i * 6 + 5.5),
                    "durationSec": 5.5,
                    "pauseAfterSec": 0.5 if i == 0 else 0.0,
                    "chunkCount": 1,
                    "charCount": 30,
                }
                for i in range(para_count)
            ],
        }
        ts_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return ts_path

    def test_extract_drive_file_id(self) -> None:
        self.assertEqual(
            extract_drive_file_id("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQr/view?usp=sharing"),
            "1AbCdEfGhIjKlMnOpQr",
        )
        self.assertEqual(extract_drive_file_id("1AbCdEfGhIjKlMnOpQr"), "1AbCdEfGhIjKlMnOpQr")

    def test_publish_drive_mode_binds_url_removes_stale_sample_and_copies_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "content"
            stale_sample, _ = self._make_mock_content_repo(repo)
            new_mp3 = tmp_path / "1.001_Dhamma_Talk_viet.mp3"
            new_mp3.write_bytes(b"MP3DATA" * 1000)
            self._make_full_sidecar(new_mp3, "1.001", para_count=2)

            res = publish_audio(
                content_repo=repo,
                talk_id="1.001",
                mp3_path=new_mp3,
                mode="drive",
                drive_file_id="1XyZaBcDeFgHiJkLmNo",
                skip_qa=True,
                skip_url_check=True,
                create_pr=False,
            )
            self.assertTrue(res["removed_temp_sample"])
            self.assertFalse(stale_sample.exists())
            expected_ts_dest = (
                repo / "public" / "assets" / "discourses" / "text" / "Aung Thu Kha" / "1.001_Dhamma_Talk_viet.timestamps.json"
            )
            self.assertTrue(expected_ts_dest.is_file())
            self.assertEqual(
                res["timestamps_repo_path"],
                "public/assets/discourses/text/Aung Thu Kha/1.001_Dhamma_Talk_viet.timestamps.json",
            )
            archive = json.loads((repo / "public" / "content" / "archive.json").read_text(encoding="utf-8"))
            self.assertEqual(
                archive["discourseMeta"]["Aung Thu Kha::Aung Thu Kha::1.001"]["externalAudioUrls"]["viet"],
                "https://drive.usercontent.google.com/download?id=1XyZaBcDeFgHiJkLmNo&export=download&confirm=t",
            )
            state = json.loads((repo / "training" / "drive_pipeline_state.json").read_text(encoding="utf-8"))
            self.assertTrue(state["talks"]["001"]["stages"]["vietAudio"])

    def test_publish_repo_mode_copies_timestamps_and_blocks_over_storage_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "content"
            self._make_mock_content_repo(repo)
            small_mp3 = tmp_path / "1.001_Dhamma_Talk_viet.mp3"
            small_mp3.write_bytes(b"\x00" * 50_000)
            self._make_full_sidecar(small_mp3, "1.001", para_count=2)

            res = publish_audio(
                content_repo=repo,
                talk_id="1.001",
                mp3_path=small_mp3,
                mode="repo",
                skip_qa=True,
            )
            self.assertEqual(
                res["timestamps_repo_path"],
                "public/assets/discourses/text/Aung Thu Kha/1.001_Dhamma_Talk_viet.timestamps.json",
            )
            self.assertTrue((repo / res["timestamps_repo_path"]).is_file())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "content"
            # Simulate 749.5 MB existing assets -> adding 2 MB breaches 750 MB guard
            self._make_mock_content_repo(repo, assets_extra_bytes=int(749.5 * 1024 * 1024))
            mp3 = tmp_path / "medium.mp3"
            mp3.write_bytes(b"\x00" * (2 * 1024 * 1024))

            with self.assertRaises(RuntimeError) as ctx:
                publish_audio(
                    content_repo=repo,
                    talk_id="1.001",
                    mp3_path=mp3,
                    mode="repo",
                    skip_qa=True,
                )
            self.assertIn("750.0 MB", str(ctx.exception))

    def test_sequential_multi_talk_publish_isolates_git_branches_and_excludes_dirty_dict_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bare_remote = tmp_path / "remote.git"
            repo = tmp_path / "content"
            bare_remote.mkdir()
            repo.mkdir()

            _git(bare_remote, "init", "--bare")
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.name", "dhamma-tts-bot")
            _git(repo, "config", "user.email", "dhamma-tts-bot@users.noreply.github.com")
            _git(repo, "remote", "add", "origin", str(bare_remote))

            self._make_mock_content_repo(repo, include_talk_1002=True)
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "chore: initial mock content repo")
            _git(repo, "push", "-u", "origin", "main")
            main_sha = _git(repo, "rev-parse", "main")

            # Simulate uncommitted working-tree change left over from dictionary sync
            dict_csv = repo / "training" / "pali_viet_tts_dictionary.csv"
            dict_csv.write_text(
                dict_csv.read_text(encoding="utf-8") + "Sangha,săng ga,không\n",
                encoding="utf-8",
            )

            mp3_1001 = tmp_path / "1.001_Dhamma_Talk_viet.mp3"
            mp3_1001.write_bytes(b"MP3_1001" * 1000)
            self._make_full_sidecar(mp3_1001, "1.001", para_count=2)

            mp3_1002 = tmp_path / "1.002_Second_Talk_viet.mp3"
            mp3_1002.write_bytes(b"MP3_1002" * 1000)
            self._make_full_sidecar(mp3_1002, "1.002", para_count=2)

            with (
                mock.patch.dict(os.environ, {"GITHUB_TOKEN": "fake_test_token_value"}),
                mock.patch(
                    "pipeline.publish_to_github._open_pr_with_rest_api",
                    side_effect=[
                        "https://github.com/theartofnoting/dhamma_content/pull/101",
                        "https://github.com/theartofnoting/dhamma_content/pull/102",
                    ],
                ) as mock_pr,
            ):
                pub1 = publish_audio(
                    content_repo=repo,
                    talk_id="1.001",
                    mp3_path=mp3_1001,
                    mode="drive",
                    drive_file_id="1DriveFileIdFor1001",
                    skip_qa=True,
                    skip_url_check=True,
                    create_pr=True,
                    base_branch="main",
                )
                pub2 = publish_audio(
                    content_repo=repo,
                    talk_id="1.002",
                    mp3_path=mp3_1002,
                    mode="drive",
                    drive_file_id="1DriveFileIdFor1002",
                    skip_qa=True,
                    skip_url_check=True,
                    create_pr=True,
                    base_branch="main",
                )

            self.assertEqual(mock_pr.call_count, 2)
            self.assertTrue(pub1["removed_temp_sample"])
            self.assertTrue(pub2["removed_temp_sample"])

            # Working repo must be cleanly back on main
            self.assertEqual(_git(repo, "rev-parse", "--abbrev-ref", "HEAD"), "main")

            # Both feature branches must branch directly from main (1 commit each, parent == main_sha)
            self.assertEqual(_git(repo, "rev-parse", "feat/viet-tts-1-001^"), main_sha)
            self.assertEqual(_git(repo, "rev-parse", "feat/viet-tts-1-002^"), main_sha)
            self.assertEqual(_git(repo, "rev-list", "--count", "main..feat/viet-tts-1-001"), "1")
            self.assertEqual(_git(repo, "rev-list", "--count", "main..feat/viet-tts-1-002"), "1")

            files_pr1 = set(_git(repo, "diff", "--name-only", "main..feat/viet-tts-1-001").splitlines())
            files_pr2 = set(_git(repo, "diff", "--name-only", "main..feat/viet-tts-1-002").splitlines())

            # Neither PR may sweep up the uncommitted dictionary sync file
            self.assertNotIn("training/pali_viet_tts_dictionary.csv", files_pr1)
            self.assertNotIn("training/pali_viet_tts_dictionary.csv", files_pr2)

            # PR 1 contains ONLY 1.001 artifacts
            self.assertIn("public/assets/discourses/audio/Aung Thu Kha/1_viet/1.001_Dhamma_Talk_viet.mp3", files_pr1)
            self.assertIn("public/assets/discourses/text/Aung Thu Kha/1.001_Dhamma_Talk_viet.timestamps.json", files_pr1)
            self.assertNotIn("public/assets/discourses/audio/Aung Thu Kha/1_viet/1.002_Second_Talk_viet.mp3", files_pr1)
            self.assertNotIn("public/assets/discourses/text/Aung Thu Kha/1.002_Second_Talk_viet.timestamps.json", files_pr1)

            # PR 2 contains ONLY 1.002 artifacts (zero carryover from PR 1)
            self.assertIn("public/assets/discourses/audio/Aung Thu Kha/1_viet/1.002_Second_Talk_viet.mp3", files_pr2)
            self.assertIn("public/assets/discourses/text/Aung Thu Kha/1.002_Second_Talk_viet.timestamps.json", files_pr2)
            self.assertNotIn("public/assets/discourses/audio/Aung Thu Kha/1_viet/1.001_Dhamma_Talk_viet.mp3", files_pr2)
            self.assertNotIn("public/assets/discourses/text/Aung Thu Kha/1.001_Dhamma_Talk_viet.timestamps.json", files_pr2)

            # Verify archive.json inside PR 2 does NOT have PR 1's viet URL
            archive_pr2 = json.loads(_git(repo, "show", "feat/viet-tts-1-002:public/content/archive.json"))
            self.assertNotIn("viet", archive_pr2["discourseMeta"]["Aung Thu Kha::Aung Thu Kha::1.001"]["externalAudioUrls"])
            self.assertIn("1DriveFileIdFor1002", archive_pr2["discourseMeta"]["Aung Thu Kha::Aung Thu Kha::1.002"]["externalAudioUrls"]["viet"])

            # Verify drive_pipeline_state.json inside PR 2 sets 002=True while leaving 001=False
            state_pr2 = json.loads(_git(repo, "show", "feat/viet-tts-1-002:training/drive_pipeline_state.json"))
            self.assertFalse(state_pr2["talks"]["001"]["stages"]["vietAudio"])
            self.assertTrue(state_pr2["talks"]["002"]["stages"]["vietAudio"])


class TestColabNotebookStructureAndSyntax(unittest.TestCase):
    def test_colab_notebook_valid_nbformat_python_ast_and_safety_rules(self) -> None:
        nb_path = REPO_ROOT / "colab" / "Dhamma_Viet_TTS_Colab.ipynb"
        self.assertTrue(nb_path.is_file(), f"Missing Colab notebook: {nb_path}")
        raw_nb = nb_path.read_text(encoding="utf-8")
        assert_zero_gmail_leak(raw_nb, label=str(nb_path))
        nb = json.loads(raw_nb)
        self.assertEqual(nb.get("nbformat"), 4)
        cells = nb.get("cells") or []
        self.assertGreaterEqual(len(cells), 7)

        all_code_sources = []
        for idx, cell in enumerate(cells):
            if cell.get("cell_type") != "code":
                continue
            src = "".join(cell.get("source") or [])
            all_code_sources.append(src)
            # Filter Colab shell magics ('!', '%') before validating pure Python syntax
            py_lines = []
            for line in src.splitlines():
                stripped = line.lstrip()
                indent = line[: len(line) - len(stripped)]
                if stripped.startswith(("!", "%")):
                    py_lines.append(f"{indent}pass")
                else:
                    py_lines.append(line)
            cleaned = "\n".join(py_lines)
            try:
                ast.parse(cleaned)
            except SyntaxError as exc:
                self.fail(f"SyntaxError in Colab code cell #{idx}: {exc}")

        combined_code = "\n".join(all_code_sources)
        self.assertIn('TARGET_TALKS = "1.001,1.002"', combined_code)
        self.assertIn('PUBLISH_MODE = "drive"', combined_code)
        self.assertIn('CACHE_DIR = DRIVE_WORKSPACE / "cache"', combined_code)
        self.assertNotIn("segments_spec=", combined_code)
        self.assertNotIn("max_segments=", combined_code)


if __name__ == "__main__":
    unittest.main()
