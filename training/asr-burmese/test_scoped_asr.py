"""Synthetic tests only; no real audio, private files, models, or provider calls."""
import json
import tempfile
import random
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import scoped_asr as s


def locate_fake(anchors, words, *, bad=False, missing=False):
    layout, spans, matches = {}, {}, {}
    off = 0
    for i, (key, raw) in enumerate(anchors.items()):
        layout[key] = {"offset": off, "text": raw}
        if missing:
            spans[key] = "NOT_LOCATED"
            matches[key] = []
        else:
            spans[key] = {"start": 10.0 + i * 30.0, "end": 20.0 + i * 30.0}
            matches[key] = [(off + (25 if bad else 0), 10.0),
                            (off + 5, 11.0), (off + len(raw) - 6, 19.0)]
        off += len(raw)
    return {"layout": layout, "spans": spans, "n": 6, "matches": matches}


def own(loc, k):
    return loc["matches"][k]


class ScopeTests(unittest.TestCase):
    def test_clock_shift_once(self):
        local = [{"text": "synthetic", "start": 2, "end": 4}]
        self.assertEqual(s.local_to_absolute(local, 1427, 10)[0],
                         {"text": "synthetic", "start": 1429, "end": 1431})

    def test_absolute_clock_rejected(self):
        with self.assertRaises(s.ScopeError):
            s.local_to_absolute([{"text": "synthetic", "start": 1429, "end": 1431}], 1427, 10)

    def test_nonmonotonic_clock_rejected(self):
        with self.assertRaises(s.ScopeError):
            s.local_to_absolute([{"text": "a", "start": 3, "end": 4},
                                 {"text": "b", "start": 1, "end": 2}], 0, 10)

    def test_recognizer_pre_cut_clock(self):
        def decode(_audio, a, b):
            self.assertEqual((a, b), (1427, 1437))
            return b"\x00" * (10 * s.SR * 4)
        words, chunks = s.recognize_window("fake", (1427, 1437),
                                           lambda _: [{"text": "x", "start": 2, "end": 4}],
                                           decode=decode)
        self.assertEqual(words[0]["start"], 1429)
        self.assertEqual(words[0]["end"], 1431)
        self.assertEqual(chunks[0]["decoded_seconds"], 10)

    def test_non_local_recognizer_rejected(self):
        decode = lambda *_: b"\x00" * (10 * s.SR * 4)
        with self.assertRaises(s.ScopeError):
            s.recognize_window("fake", (1427, 1437),
                               lambda _: [{"text": "x", "start": 1429, "end": 1431}], decode=decode)

    def test_empty_not_certified(self):
        result = s.aligned_words("synthetic", [], locate_fake, own, (0, 30))
        self.assertEqual(result["status"], "UNLOCATED_OR_UNSAFE")
        self.assertFalse(result["acoustic_pass"])

    def test_strict_containment(self):
        text = "A" * 100
        words = [{"text": "left", "start": 9, "end": 11},
                 {"text": "inside", "start": 11, "end": 14},
                 {"text": "right", "start": 19, "end": 21}]
        out = s.aligned_words(text, words, locate_fake, own, (0, 30))
        self.assertEqual(out["machine_locator_sec"], [10.0, 20.0])
        self.assertEqual([w["text"] for w in out["words"]], ["inside"])

    def test_bad_edge_no_extrapolation(self):
        words = [{"text": "x", "start": 11, "end": 12}]
        out = s.aligned_words("A" * 100, words,
                              lambda a, w: locate_fake(a, w, bad=True), own, (0, 30))
        self.assertEqual(out["status"], "UNLOCATED_OR_UNSAFE")
        self.assertEqual(out["words"], [])

    def test_missing_edge_no_scope(self):
        out = s.aligned_words("A" * 300, [{"text": "x", "start": 11, "end": 12}],
                              lambda a, w: locate_fake(a, w, missing=True), own, (0, 60))
        self.assertEqual(out["words"], [])

    def test_real_locator_synthetic_burmese(self):
        # Generated characters, not natural-language content or project data.
        helper_path = Path(__file__).resolve().parent.parent / "translation-burmese" / "flash_audio_review"
        sys.path.insert(0, str(helper_path))
        from tinyasr_check import locate, own_anchors
        rng = random.Random(123)
        source = "".join(chr(0x1000 + rng.randrange(33)) for _ in range(300))
        words = [{"text": "OUTSIDE", "start": 0, "end": 1}]
        for i in range(0, len(source), 6):
            k = i // 6
            words.append({"text": source[i:i+6], "start": 5+k, "end": 6+k})
        words.append({"text": "OUTSIDE", "start": 56, "end": 57})
        result = s.aligned_words(source, words, locate, own_anchors, (0, 60))
        self.assertEqual(result["status"], "MACHINE_LOCATOR_OWNER_REVIEW")
        self.assertTrue(result["words"])
        self.assertNotIn("OUTSIDE", "".join(w["text"] for w in result["words"]))

    def test_short_anchor_not_overlapped(self):
        self.assertEqual(set(s.make_anchors("A" * 180)), {"whole"})
        self.assertEqual(set(s.make_anchors("A" * 300)), {"begin", "end"})

    def test_utf16_exact_and_surrogate(self):
        self.assertEqual(s.utf16_slice("a😀b", 1, 3), "😀")
        with self.assertRaises(s.ScopeError):
            s.utf16_slice("a😀b", 1, 2)

    def test_range_window_rejected(self):
        for w in ([-1, 4], [3, 11], [10, 10], [0, float("nan")], None):
            with self.assertRaises(s.ScopeError):
                s.valid_window(w, 10)

    def test_pinned_read_and_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "source.txt"
            p.write_bytes(b"synthetic")
            self.assertEqual(s.read_pinned(p, s.sha_file(p), text=True), "synthetic")
            with self.assertRaises(s.ScopeError):
                s.read_pinned(p, "0" * 64, text=True)

    def test_output_and_resume_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            data = {"status": "MACHINE_LOCATOR_OWNER_REVIEW", "acoustic_pass": False,
                    "words": [{"text": "inside", "start": 11, "end": 12}], "model": "test"}
            receipt = s.output_pair(p, "sample", dict(data))
            self.assertEqual(s.verify_existing(p, "sample", {"model": "test"}), receipt)
            with self.assertRaises(s.ScopeError):
                s.output_pair(p, "sample", dict(data))
            with self.assertRaises(s.ScopeError):
                s.verify_existing(p, "sample", {"model": "other"})

    def test_partial_checkpoint_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "sample.txt").write_text("partial")
            with self.assertRaises(s.ScopeError):
                s.verify_existing(p, "sample", {})

    def test_scoped_manifest_does_not_persist_outside_words(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            repo = p / "checkout"
            repo.mkdir()
            audio, raw, manifest, out = p / "sound", p / "raw", p / "conf", p / "private"
            audio.write_bytes(b"fake audio bytes")
            raw.write_text("A" * 100, encoding="utf-8")
            config = {
                "approval": "PRIVATE_MACHINE_REVIEW_ONLY",
                "talks": [{"job_id": "demo", "mode": "scoped", "audio_path": str(audio),
                           "audio_sha256": s.sha_file(audio), "raw_path": str(raw),
                           "raw_sha256": s.sha_file(raw), "ranges": [
                               {"source_range_utf16": [0, 100],
                                "source_sha256": s.sha_file(raw), "search_window_sec": [0, 30]}]}]}
            manifest.write_text(json.dumps(config), encoding="utf-8")
            words = [{"text": "OUTSIDE", "start": 1, "end": 3},
                     {"text": "inside", "start": 11, "end": 12}]
            with patch.object(s, "duration", return_value=30), patch.object(
                    s, "recognize_window", return_value=(words, [])) as recognizer:
                receipts = s.run_manifest(manifest, out, None, locate_fake, own, {"model": "test"}, repo)
                self.assertEqual(len(receipts), 1)
                self.assertEqual((out / "demo-000.txt").read_text(), "inside\n")
                self.assertNotIn("OUTSIDE", (out / "demo-000.json").read_text())
                # Valid hash-checked prior result skips ASR on resume.
                s.run_manifest(manifest, out, None, locate_fake, own, {"model": "test"}, repo)
                self.assertEqual(recognizer.call_count, 1)

    def test_private_output_outside_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            manifest = p / "config"
            manifest.write_text(json.dumps({"approval": "PRIVATE_MACHINE_REVIEW_ONLY"}))
            with self.assertRaises(s.ScopeError):
                s.run_manifest(manifest, p / "output", None, locate_fake, own, {}, p)


class NotebookTests(unittest.TestCase):
    def test_clean_notebooks(self):
        base = Path(__file__).resolve().parent
        import ast
        import re
        for file in ("AON_TinyASR_Scoped_Review.ipynb", "AON_Whisper_Scoped_Review.ipynb"):
            raw = (base / file).read_text(encoding="utf-8")
            d = json.loads(raw)
            self.assertEqual(d["nbformat"], 4)
            self.assertNotRegex(raw, r"(?:drive\.google\.com/(?:file/d|drive/folders)/|colab\.research\.google\.com/drive/|@gmail\.com|AIza[A-Za-z0-9_-]{30,}|sk-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,})")
            for cell in d["cells"]:
                self.assertNotIn("attachments", cell)
                if cell["cell_type"] == "code":
                    self.assertIsNone(cell["execution_count"])
                    self.assertEqual(cell["outputs"], [])
                    ast.parse("".join(cell["source"]))

    def test_manifest_example_is_not_real(self):
        d = json.loads((Path(__file__).parent / "scoped_asr_manifest.example.json").read_text())
        sample = d["talks"][0]
        self.assertEqual(sample["audio_sha256"], "0" * 64)
        self.assertEqual(sample["raw_sha256"], "0" * 64)
        self.assertEqual(sample["ranges"][0]["source_sha256"], "0" * 64)

if __name__ == "__main__":
    unittest.main()
