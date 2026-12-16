#!/usr/bin/env python3
"""Unit tests for dhamma-viet-tts-pipeline (zero GPU / network required)."""

from __future__ import annotations

import ast
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from pipeline.cit_tts_engine import audit_audio_chunk, chunk_cache_key
from pipeline.common import (
    REPO_ROOT,
    assert_zero_gmail_leak,
    parse_segment_spec,
    split_paragraph_for_tts,
)
from pipeline.publish_to_github import extract_drive_file_id, publish_audio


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

    def test_assert_zero_gmail_leak(self) -> None:
        assert_zero_gmail_leak("Clean Dhamma talk transcript without emails.", "ok_sample")
        with self.assertRaises(ValueError):
            assert_zero_gmail_leak("Contact user at hidden.person" + "@gmail.com", "bad_sample")


class TestAcousticChunkQA(unittest.TestCase):
    def _tone(self, sec: float, sr: int = 24000, amp: float = 0.25) -> np.ndarray:
        t = np.arange(int(sec * sr), dtype=np.float32) / sr
        return (amp * np.sin(2.0 * math.pi * 220.0 * t)).astype(np.float32)

    def test_audit_passes_valid_speech_wave(self) -> None:
        wav = self._tone(2.2)
        ok, reason = audit_audio_chunk(wav, 24000, "Đây là một câu kiểm thử phát âm chuẩn xác.")
        self.assertTrue(ok, reason)

    def test_audit_rejects_empty_and_quiet_audio(self) -> None:
        ok_empty, _ = audit_audio_chunk(np.array([], dtype=np.float32), 24000, "Xin chào")
        self.assertFalse(ok_empty)
        quiet = self._tone(1.5, amp=0.001)
        ok_quiet, _ = audit_audio_chunk(quiet, 24000, "Xin chào")
        self.assertFalse(ok_quiet)

    def test_audit_rejects_internal_dead_silence_gap_over_limit(self) -> None:
        sr = 24000
        part1 = self._tone(0.8, sr=sr, amp=0.25)
        dead_gap = np.zeros(int(2.8 * sr), dtype=np.float32)
        part2 = self._tone(0.8, sr=sr, amp=0.25)
        combined = np.concatenate([part1, dead_gap, part2])
        ok, reason = audit_audio_chunk(combined, sr, "Đoạn văn kiểm tra khoảng lặng chết bên trong âm thanh.")
        self.assertFalse(ok)
        self.assertIn("silence", reason.lower())

    def test_audit_rejects_babble_and_truncation(self) -> None:
        # Runaway loop (45s for 20 chars)
        ok_babble, reason_b = audit_audio_chunk(self._tone(45.0), 24000, "Ngắn gọn mười chữ.")
        self.assertFalse(ok_babble)
        self.assertIn("loop", reason_b.lower())

        # Truncated output (0.8s for 120 chars)
        long_text = "A" * 120
        ok_trunc, reason_t = audit_audio_chunk(self._tone(0.8), 24000, long_text)
        self.assertFalse(ok_trunc)
        self.assertIn("truncated", reason_t.lower())


class TestPublishingWorkflow(unittest.TestCase):
    def _make_mock_content_repo(self, root: Path, assets_extra_bytes: int = 0) -> tuple[Path, Path]:
        text_dir = root / "public" / "assets" / "discourses" / "text" / "Aung Thu Kha"
        audio_dir = root / "public" / "assets" / "discourses" / "audio" / "Aung Thu Kha" / "1_viet"
        content_dir = root / "public" / "content"
        training_dir = root / "training"
        text_dir.mkdir(parents=True, exist_ok=True)
        audio_dir.mkdir(parents=True, exist_ok=True)
        content_dir.mkdir(parents=True, exist_ok=True)
        training_dir.mkdir(parents=True, exist_ok=True)

        (text_dir / "1.001_Dhamma_Talk_viet.txt").write_text(
            "Số 1.001. Test Talk\n[00:00] Nội dung kiểm thử.\n", encoding="utf-8"
        )
        # Stale temp sample inside 1_viet/
        stale_sample = audio_dir / "1.001_Dhamma_Talk_viet.mp3"
        stale_sample.write_bytes(b"FAKE_SAMPLE_BYTES")

        if assets_extra_bytes > 0:
            filler = root / "public" / "assets" / "filler.bin"
            filler.write_bytes(b"\x00")
            os.truncate(filler, assets_extra_bytes)

        archive = {
            "discourseMeta": {
                "Aung Thu Kha::Aung Thu Kha::1.001": {
                    "number": "1.001",
                    "externalAudioUrls": {"burm": "https://drive.usercontent.google.com/download?id=BURM12345678&export=download&confirm=t"},
                }
            }
        }
        (content_dir / "archive.json").write_text(json.dumps(archive, indent=2), encoding="utf-8")

        state = {
            "folderCode": "01",
            "talks": {
                "001": {
                    "number": "001",
                    "stages": {"vietTxt": True, "vietAudio": False},
                    "updatedAt": "2026-01-01T00:00:00.000Z",
                    "lastMessage": "Pending",
                }
            },
        }
        (training_dir / "drive_pipeline_state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
        return stale_sample, root

    def test_extract_drive_file_id(self) -> None:
        self.assertEqual(
            extract_drive_file_id("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQr/view?usp=sharing"),
            "1AbCdEfGhIjKlMnOpQr",
        )
        self.assertEqual(extract_drive_file_id("1AbCdEfGhIjKlMnOpQr"), "1AbCdEfGhIjKlMnOpQr")

    def test_publish_drive_mode_binds_url_and_removes_stale_sample(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "content"
            stale_sample, _ = self._make_mock_content_repo(repo)
            new_mp3 = tmp_path / "1.001_full.mp3"
            new_mp3.write_bytes(b"MP3DATA" * 1000)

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
            archive = json.loads((repo / "public" / "content" / "archive.json").read_text(encoding="utf-8"))
            self.assertEqual(
                archive["discourseMeta"]["Aung Thu Kha::Aung Thu Kha::1.001"]["externalAudioUrls"]["viet"],
                "https://drive.usercontent.google.com/download?id=1XyZaBcDeFgHiJkLmNo&export=download&confirm=t",
            )
            state = json.loads((repo / "training" / "drive_pipeline_state.json").read_text(encoding="utf-8"))
            self.assertTrue(state["talks"]["001"]["stages"]["vietAudio"])

    def test_publish_repo_mode_blocks_over_storage_budget_and_oversize_file(self) -> None:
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


class TestColabNotebookStructureAndSyntax(unittest.TestCase):
    def test_colab_notebook_valid_nbformat_and_python_ast(self) -> None:
        nb_path = REPO_ROOT / "colab" / "Dhamma_Viet_TTS_Colab.ipynb"
        self.assertTrue(nb_path.is_file(), f"Missing Colab notebook: {nb_path}")
        nb = json.loads(nb_path.read_text(encoding="utf-8"))
        self.assertEqual(nb.get("nbformat"), 4)
        cells = nb.get("cells") or []
        self.assertGreaterEqual(len(cells), 7)

        for idx, cell in enumerate(cells):
            if cell.get("cell_type") != "code":
                continue
            src = "".join(cell.get("source") or [])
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


if __name__ == "__main__":
    unittest.main()
