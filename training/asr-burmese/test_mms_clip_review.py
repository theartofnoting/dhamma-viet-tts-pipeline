"""Synthetic only; no model, audio, remote inference, or real source."""
import json
import tempfile
import unittest
from pathlib import Path
from mms_clip_review import run_ctc_clips
from scoped_asr import ScopeError, sha_bytes, SR

class CTCClipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root/"repo"
        self.repo.mkdir()
        self.out = self.root/"out"
        self.audio = self.root/"fake.audio"
        self.audio.write_bytes(b"synthetic")
        self.raw = self.root/"source.txt"
        self.raw.write_text("synthetic raw")
        self.pcm = b"\0" * (12*4*SR)
        self.path = self.root/"manifest.json"
        self.job = dict(job_id="test",audio_path=str(self.audio),audio_sha256=sha_bytes(b"synthetic"),
                        raw_path=str(self.raw),raw_sha256=sha_bytes(b"synthetic raw"),
                        source_range_utf16=[0,9],source_sha256=sha_bytes(b"synthetic"),
                        approved_clip_sec=[1427,1439],decoded_pcm_sha256=sha_bytes(self.pcm))
        self.manifest = dict(approval="PRIVATE_EXACT_CLIP_MACHINE_REVIEW_ONLY",clips=[self.job])
        self.seen = 0
    def rec(self, pcm):
        self.assertEqual(pcm,self.pcm)
        self.seen += 1
        return "synthetic ASR"
    def dec(self, audio, a, b):
        self.assertEqual((a,b),(1427,1439))
        return self.pcm
    def run_clip(self,recognize=None,decode=None):
        self.path.write_text(json.dumps(self.manifest))
        return run_ctc_clips(self.path,self.out,recognize or self.rec,{"engine":"synthetic"},
                             self.repo,decode=decode or self.dec,measure=lambda _:2000)
    def test_exact_clip_no_word_clock(self):
        r=self.run_clip()[0]
        self.assertEqual(r["approved_clip_sec"],[1427,1439])
        self.assertFalse(r["word_timestamps"])
        self.assertIsNone(r["machine_locator_sec"])
        self.assertFalse(r["audio_pass"])
        self.assertFalse((self.out/"test.ctc.private.txt").exists())
        self.assertNotIn("synthetic ASR",(self.out/"test.ctc.receipt.json").read_text())
        self.assertEqual(self.run_clip()[0],r)
        self.assertEqual(self.seen,1)
    def test_explicit_retention(self):
        self.job["retain_clip_text"]=True
        r=self.run_clip()[0]
        self.assertEqual((self.out/"test.ctc.private.txt").read_text(),"synthetic ASR")
        self.assertEqual(r["text_sha256"],sha_bytes(b"synthetic ASR"))
    def test_blank_not_no_speech(self):
        self.assertEqual(self.run_clip(lambda _: "")[0]["status"],"NO_MACHINE_TEXT_NOT_NO_SPEECH")
    def test_wrong_pcm(self):
        self.job["decoded_pcm_sha256"]="0"*64
        with self.assertRaises(ScopeError): self.run_clip()
        self.assertEqual(self.seen,0)
    def test_wrong_source(self):
        self.job["source_sha256"]="0"*64
        with self.assertRaises(ScopeError): self.run_clip()
        self.assertEqual(self.seen,0)
    def test_window_not_approved(self):
        self.manifest["approval"]="PRIVATE_MACHINE_REVIEW_ONLY"
        with self.assertRaises(ScopeError): self.run_clip()
    def test_long_clip(self):
        self.job["approved_clip_sec"]=[1427,1460]
        with self.assertRaises(ScopeError): self.run_clip()
    def test_checkpoint_no_overwrite(self):
        self.run_clip()
        self.job["retain_clip_text"]=True
        with self.assertRaises(ScopeError): self.run_clip()
    def test_notimestamp_dict(self):
        with self.assertRaises(ScopeError): self.run_clip(lambda _: {"text":"x","start":2,"end":4})
    def test_private_output_outside_repo(self):
        self.out=self.repo/"outputs"
        with self.assertRaises(ScopeError): self.run_clip()
    def test_missing_PCM(self):
        with self.assertRaises(ScopeError): self.run_clip(decode=lambda *_:b"")
