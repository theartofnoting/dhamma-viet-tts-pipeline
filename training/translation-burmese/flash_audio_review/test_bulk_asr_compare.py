"""Public synthetic fixtures; exercise the actual bulk compare CLI, no ASR/API."""
import copy
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "asr-burmese" / "compare_asr_receipts.py"
SOURCE = hashlib.sha256(b"synthetic source").hexdigest()
CLIP = hashlib.sha256(b"synthetic clip").hexdigest()
PCM = hashlib.sha256(b"synthetic pcm").hexdigest()
REV = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
EXACT = "SCOPED_EXACT_CLIP_MACHINE_AGREEMENT"
CONTEXT = "SCOPED_CONTEXTUAL_MACHINE_AGREEMENT_NOT_EXACT_CLIP"


class BulkCompareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.out = self.base / "out"
        self.m = self.base / "manifest.json"

    def receipt(self, name, doc):
        path = self.base / (name + ".json")
        raw = json.dumps(doc, ensure_ascii=False).encode("utf-8")
        path.write_bytes(raw)
        return {"path": path.name, "sha256": hashlib.sha256(raw).hexdigest()}

    def make(self, tiny="84,000", scribe="84,000", values=None, *, exact=True,
             kind="number", cue=None, left="before", right="after"):
        tiny_words = [{"text": left, "start": 101, "end": 102},
                      {"text": tiny, "start": 102, "end": 103},
                      {"text": right, "start": 103, "end": 104}]
        tr = {"model_revision": REV, "source_sha256": SOURCE,
              "status": "MACHINE_CANDIDATE_ONLY_NO_AUDIO_PASS",
              "clip_original_sec": [100, 108] if exact else [90, 120],
              "words": tiny_words, "pcm_sha256": PCM}
        if exact:
            tr["clip_sha256"] = CLIP
        sr = {"request_status": 200, "provider_language": "mya",
              "gate": "MACHINE_EVIDENCE_ONLY_NO_AUDIO_PASS",
              "receipt": {"model_id": "scribe_v3", "language": "mya",
                          "source_sha256": SOURCE, "clip_sha256": CLIP,
                          "start_s": 100, "end_s": 108, "clip_duration_s": 8,
                          "gate": "MACHINE_EVIDENCE_ONLY_NO_AUDIO_PASS"},
              "text": left + scribe + right,
              "words": [{"text": t, "original_sec": [101 + i, 102 + i],
                         "clip_relative_sec": [1 + i, 2 + i]} for i, t in
                        enumerate([left, scribe, right])], "out_of_range_words_rejected": 0}
        target = {"kind": kind, "left": left, "right": right, "values": values or [tiny]}
        if cue is not None:
            target["explicit_cue"] = cue
        job = {"target_id": "synthetic-1", "target_locator": "C001@100", "source_sha256": SOURCE, "clip_sha256": CLIP,
               "absolute_source_sec": [100, 108], "scope_status": "OWNER_APPROVED_ORDINARY_LECTURE",
               "holds": [], "target": target,
               "receipts": {"tiny": self.receipt("tiny", tr), "scribe": self.receipt("scribe", sr)}}
        return job, tr, sr

    def run_cli(self, jobs, expect_code=0):
        self.m.write_text(json.dumps({"approval": "PRIVATE_MACHINE_REVIEW_ONLY", "targets": jobs},
                                     ensure_ascii=False), encoding="utf-8")
        p = subprocess.run([sys.executable, str(SCRIPT), str(self.m), str(self.out)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, expect_code, p.stderr)
        if expect_code:
            return p.stderr
        counts = json.loads(p.stdout)
        # One run normally produces one summary; after resume use current manifest pin.
        manifest_sha = hashlib.sha256(self.m.read_bytes()).hexdigest()
        for path in self.out.glob("summary-*.json"):
            report = json.loads(path.read_text())
            if report["manifest_sha256"] == manifest_sha and report["counts"] == counts:
                self.assertEqual(report["counts"], counts)
                with path.with_suffix(".csv").open(encoding="utf-8") as f:
                    self.assertEqual(len(list(csv.DictReader(f))), len(jobs))
                for item in report["targets"]:
                    for flag in ("audio_pass", "role_pass", "rights_pass", "tts_pass",
                                 "publication_pass", "training_eligible"):
                        self.assertIs(item[flag], False)
                return report["targets"]
        self.fail("No compiled report with matching manifest pin")

    def test_exact_same_clip_and_resume(self):
        job, _, _ = self.make()
        self.assertEqual(self.run_cli([job])[0]["status"], EXACT)
        snapshot = {x.name: x.read_bytes() for x in self.out.iterdir()}
        self.assertEqual(self.run_cli([job])[0]["status"], EXACT)
        self.assertEqual(snapshot, {x.name: x.read_bytes() for x in self.out.iterdir()})

    def test_contextual_overlap_distinct_status(self):
        job, _, _ = self.make(exact=False)
        self.assertEqual(self.run_cli([job])[0]["status"], CONTEXT)

    def test_74k_vs_84k(self):
        job, _, _ = self.make(tiny="84,000", scribe="74,000", values=["84,000", "74,000"])
        row = self.run_cli([job])[0]
        self.assertEqual(row["status"], "HOLD")
        self.assertEqual(row["reason"], "MACHINE_TARGET_DISAGREEMENT")

    def test_3_vs_83_no_substring(self):
        job, _, _ = self.make(tiny="3", scribe="83", values=["3"])
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")

    def test_mana_vs_homophone(self):
        job, _, _ = self.make(tiny="မာန်", scribe="မှန်", values=["မာန်", "မှန်"], kind="term")
        self.assertEqual(self.run_cli([job])[0]["reason"], "MACHINE_TARGET_DISAGREEMENT")

    def test_explicit_negation_missing(self):
        job, _, _ = self.make(tiny="notaccept", scribe="accept", values=["notaccept"],
                              kind="polarity", cue="not")
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")

    def test_no_absence_based_polarity(self):
        job, _, _ = self.make(tiny="accept", scribe="accept", values=["accept"],
                              kind="polarity")
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")

    def test_same_interval_different_claimed_clip_hash(self):
        job, tr, _ = self.make()
        tr["clip_sha256"] = PCM
        job["receipts"]["tiny"] = self.receipt("tiny", tr)
        self.assertEqual(self.run_cli([job])[0]["reason"], "TINY_CLIP_SHA_OR_INTERVAL_MISMATCH")

    def test_source_mismatch(self):
        job, _, sr = self.make()
        sr["receipt"]["source_sha256"] = PCM
        job["receipts"]["scribe"] = self.receipt("scribe", sr)
        self.assertEqual(self.run_cli([job])[0]["reason"], "SOURCE_SHA_MISMATCH")

    def test_invalid_word_clock(self):
        job, _, sr = self.make()
        sr["words"][1]["original_sec"] = [202, 203]
        job["receipts"]["scribe"] = self.receipt("scribe", sr)
        self.assertEqual(self.run_cli([job])[0]["reason"], "DOUBLE_SHIFT_OR_CLOCK_MISMATCH")

    def test_context_word_outside_approved_clip(self):
        job, tr, _ = self.make(exact=False)
        tr["words"][0]["start"], tr["words"][0]["end"] = 99, 100
        job["receipts"]["tiny"] = self.receipt("tiny", tr)
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")

    def test_duplicate_targets_invalid(self):
        job, _, _ = self.make()
        self.assertIn("DUPLICATE", self.run_cli([job, copy.deepcopy(job)], expect_code=2))
        second = copy.deepcopy(job)
        second["target_id"] = "synthetic-2"
        self.assertIn("DUPLICATE_TARGET_SCOPE", self.run_cli([job, second], expect_code=2))

    def test_missing_receipt_then_resume(self):
        job, _, _ = self.make()
        raw = (self.base / "tiny.json").read_bytes()
        (self.base / "tiny.json").unlink()
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")
        (self.base / "tiny.json").write_bytes(raw)
        self.assertEqual(self.run_cli([job])[0]["status"], EXACT)
        self.assertEqual(len(list(self.out.glob("summary-*.json"))), 2)

    def test_receipt_hash_tampering_holds(self):
        job, _, _ = self.make()
        with (self.base / "tiny.json").open("ab") as f:
            f.write(b" ")
        self.assertEqual(self.run_cli([job])[0]["reason"], "RECEIPT_SHA_MISMATCH")

    def test_role_hold_no_read(self):
        job, _, _ = self.make()
        job["holds"] = ["ROLE"]
        (self.base / "tiny.json").unlink()
        self.assertEqual(self.run_cli([job])[0]["reason"], "UNAPPROVED_SCOPE_OR_HOLD")

    def test_owner_resolution_never_asr_again(self):
        job, _, _ = self.make()
        job["owner_resolution"] = "synthetic-decision"
        job.pop("receipts")
        self.assertEqual(self.run_cli([job])[0]["status"], "OWNER_RESOLUTION_KEEP")

    def test_fused_number_not_equal(self):
        job, _, _ = self.make(tiny="50၊100", scribe="50100", values=["50၊100", "50100"])
        self.assertEqual(self.run_cli([job])[0]["reason"], "MACHINE_TARGET_DISAGREEMENT")

    def test_duplicate_phrase_and_zero_clock(self):
        job, tr, _ = self.make()
        tr["words"] += [{"text": "before84,000after", "start": 104, "end": 105}]
        job["receipts"]["tiny"] = self.receipt("tiny", tr)
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")

    def test_zero_duration_numeric_token(self):
        job, _, sr = self.make()
        sr["words"][1]["original_sec"] = [102, 102]
        sr["words"][1]["clip_relative_sec"] = [2, 2]
        job["receipts"]["scribe"] = self.receipt("scribe", sr)
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")

    def test_no_duplicate_stomp(self):
        job, _, _ = self.make()
        self.run_cli([job])
        target = next(x for x in self.out.glob("synthetic-*.json"))
        target.write_text("tampered")
        self.assertIn("CHECKPOINT_MISMATCH", self.run_cli([job], expect_code=2))

    def test_decimal_script_normalization(self):
        job, _, _ = self.make(tiny="84000", scribe="၈၄၀၀၀", values=["84000"])
        self.assertEqual(self.run_cli([job])[0]["status"], EXACT)

    def test_missing_context_holds(self):
        job, _, _ = self.make()
        job["target"]["left"] = ""
        self.assertEqual(self.run_cli([job])[0]["status"], "HOLD")

    def test_same_file_not_independent(self):
        job, _, _ = self.make()
        job["receipts"]["tiny"] = job["receipts"]["scribe"]
        self.assertEqual(self.run_cli([job])[0]["reason"], "NON_INDEPENDENT_RECEIPTS")

    def test_pr23_native_shape_contextual(self):
        job, tr, _ = self.make(exact=False)
        tr["model"] = {"engine": "tinyasr", "revision": REV, "language": "my"}
        tr.pop("model_revision")
        tr["audio_sha256"] = tr.pop("source_sha256")
        tr["source_sha256"] = PCM  # RAW range pin is distinct from original audio
        tr["raw_sha256"] = SOURCE
        tr["source_range_utf16"] = [10, 22]
        job["raw_pin"] = {"raw_sha256": SOURCE, "source_range_utf16": [10, 22], "source_sha256": PCM}
        tr["search_window_sec"] = tr.pop("clip_original_sec")
        tr["chunks"] = [{"search_sec": tr["search_window_sec"],
                         "decoded_pcm_sha256": tr.pop("pcm_sha256")}]
        tr["status"] = "MACHINE_LOCATOR_OWNER_REVIEW"
        job["receipts"]["tiny"] = self.receipt("tiny", tr)
        self.assertEqual(self.run_cli([job])[0]["status"], CONTEXT)


    def test_same_phrase_disjoint_clock_hold(self):
        job, tr, _ = self.make()
        for i, word in enumerate(tr["words"]):
            word["start"], word["end"] = 104 + i, 105 + i
        job["receipts"]["tiny"] = self.receipt("tiny", tr)
        row = self.run_cli([job])[0]
        self.assertEqual(row["reason"], "MACHINE_TARGET_WORD_TIME_DISAGREEMENT")
        self.assertEqual(row["machine_readings"]["tiny"]["target_word_sec"], [105, 106])
        self.assertEqual(row["machine_readings"]["scribe"]["target_word_sec"], [102, 103])

    def test_nested_tiny_privacy_hold(self):
        job, tr, _ = self.make(exact=False)
        tr["windows"] = [{"window": tr.pop("clip_original_sec"), "words": tr.pop("words"),
                          "pcm_sha256": tr.pop("pcm_sha256"), "privacy_hold": True}]
        job["receipts"]["tiny"] = self.receipt("tiny", tr)
        self.assertEqual(self.run_cli([job])[0]["reason"], "RECEIPT_HOLD_OR_UNSUPPORTED_PASS")

    def test_owner_duplicate_alternatives_do_not_bypass(self):
        job, _, _ = self.make()
        other = copy.deepcopy(job)
        job["owner_resolution"] = "synthetic-owner-keep"
        other["target_id"] = "synthetic-2"
        other["target"]["values"].append("74,000")
        self.assertIn("DUPLICATE_TARGET_SCOPE", self.run_cli([job, other], expect_code=2))
        other["target_locator"] = "different-spelling-of-same-locator"
        self.assertIn("DUPLICATE_TARGET_CONTEXT", self.run_cli([job, other], expect_code=2))

    def test_unrelated_pr23_raw_range_hold(self):
        job, tr, _ = self.make(exact=False)
        tr["model"] = {"engine": "tinyasr", "revision": REV}
        tr["audio_sha256"] = tr.pop("source_sha256")
        tr["source_sha256"] = PCM
        tr["raw_sha256"] = SOURCE
        tr["source_range_utf16"] = [10, 22]
        tr["status"] = "MACHINE_LOCATOR_OWNER_REVIEW"
        job["raw_pin"] = {"raw_sha256": SOURCE, "source_range_utf16": [23, 35], "source_sha256": PCM}
        job["receipts"]["tiny"] = self.receipt("tiny", tr)
        self.assertEqual(self.run_cli([job])[0]["reason"], "SCOPED_RAW_PIN_MISMATCH")


    def test_number_not_substring_of_fused_unicode_left(self):
        job, tr, sr = self.make(tiny="၂၀", scribe="၂၀", values=["၂၀"], left="၁", right="ထပ်")
        # Both models returned one fused token (120), not standalone 20.
        tr["words"] = [{"text": "၁၂၀ထပ်", "start": 101, "end": 104}]
        sr["text"] = "၁၂၀ထပ်"
        sr["words"] = [{"text": "၁၂၀ထပ်", "original_sec": [101, 104], "clip_relative_sec": [1, 4]}]
        job["receipts"] = {"tiny": self.receipt("tiny", tr), "scribe": self.receipt("scribe", sr)}
        row = self.run_cli([job])[0]
        self.assertEqual(row["status"], "HOLD")
        for name in ("tiny", "scribe"):
            self.assertEqual(row["machine_readings"][name]["reason"], "AMBIGUOUS_NUMERIC_BOUNDARY")

    def test_number_not_substring_across_separator(self):
        job, tr, sr = self.make(tiny="၂၀", scribe="၂၀", values=["၂၀"], left="၁၊", right="ထပ်")
        tr["words"] = [{"text": "၁၊၂၀ထပ်", "start": 101, "end": 104}]
        sr["text"] = "၁၊၂၀ထပ်"
        sr["words"] = [{"text": "၁၊၂၀ထပ်", "original_sec": [101, 104], "clip_relative_sec": [1, 4]}]
        job["receipts"] = {"tiny": self.receipt("tiny", tr), "scribe": self.receipt("scribe", sr)}
        row = self.run_cli([job])[0]
        self.assertEqual(row["status"], "HOLD")
        self.assertEqual(row["machine_readings"]["tiny"]["reason"], "AMBIGUOUS_NUMERIC_BOUNDARY")

    def test_number_not_substring_of_fused_right(self):
        job, tr, sr = self.make(tiny="၃", scribe="၃", values=["၃"], left="အဆင့်", right="၀၀")
        tr["words"] = [{"text": "အဆင့်၃၀၀", "start": 101, "end": 104}]
        sr["text"] = "အဆင့်၃၀၀"
        sr["words"] = [{"text": "အဆင့်၃၀၀", "original_sec": [101, 104], "clip_relative_sec": [1, 4]}]
        job["receipts"] = {"tiny": self.receipt("tiny", tr), "scribe": self.receipt("scribe", sr)}
        row = self.run_cli([job])[0]
        self.assertEqual(row["status"], "HOLD")
        self.assertEqual(row["machine_readings"]["scribe"]["reason"], "AMBIGUOUS_NUMERIC_BOUNDARY")

    def test_standalone_decimal_and_complete_sequence_still_agree(self):
        job, _, _ = self.make(tiny="၂၀", scribe="20", values=["20"], left="အထပ်", right="ထပ်")
        self.assertEqual(self.run_cli([job])[0]["status"], EXACT)
        # A complete explicitly anchored sequence is a valid target; the tool
        # must not silently match only one internal number.
        job, _, _ = self.make(tiny="1၊20", scribe="1၊20", values=["1၊20"], left="before", right="after")
        self.assertEqual(self.run_cli([job])[0]["status"], EXACT)


    def test_invisible_unicode_separator_cannot_hide_adjacent_digits(self):
        job, tr, sr = self.make(tiny="20", scribe="20", values=["20"], left="١\u200b", right="ထပ်")
        # Arabic-Indic one plus a zero-width separator is still adjacent digits.
        fused = "١\u200b20ထပ်"
        tr["words"] = [{"text": fused, "start": 101, "end": 104}]
        sr["text"] = fused
        sr["words"] = [{"text": fused, "original_sec": [101, 104], "clip_relative_sec": [1, 4]}]
        job["receipts"] = {"tiny": self.receipt("tiny", tr), "scribe": self.receipt("scribe", sr)}
        row = self.run_cli([job])[0]
        self.assertEqual(row["status"], "HOLD")
        self.assertEqual(row["machine_readings"]["tiny"]["reason"], "AMBIGUOUS_NUMERIC_BOUNDARY")


    def make_target_only(self, tiny="neutralword", scribe="neutralword", value="neutralword",
                         kind="term", exact=True, window=None):
        job, tr, sr = self.make(tiny=tiny, scribe=scribe, exact=exact, kind=kind)
        # Scribe preserves explicit spacing; Tiny uses whole word tokens.
        sr["words"] = [
            {"text":"before", "original_sec":[101,101.5], "clip_relative_sec":[1,1.5]},
            {"text":" ", "original_sec":[101.5,102], "clip_relative_sec":[1.5,2]},
            {"text":scribe, "original_sec":[102,103], "clip_relative_sec":[2,3]},
            {"text":" ", "original_sec":[103,103.2], "clip_relative_sec":[3,3.2]},
            {"text":"after", "original_sec":[103.2,104], "clip_relative_sec":[3.2,4]}]
        sr["text"] = "before " + scribe + " after"
        job["receipts"]["scribe"] = self.receipt("scribe",sr)
        job["target"] = {"kind":kind, "values":[value]}
        loc = {"status":"INDEPENDENT_TARGET_LOCATION_ONLY",
               "scope_status":"OWNER_APPROVED_ORDINARY_LECTURE", "holds":[],
               "source_sha256":SOURCE,"clip_sha256":CLIP,
               "target_locator":job["target_locator"], "target":copy.deepcopy(job["target"]),
               "receipt_sha256":{k:v["sha256"] for k,v in job["receipts"].items()},
               "target_word_window_sec":window or [101.9,103.1],
               "reviewer":"synthetic-independent-reviewer","independent_review_ref":"synthetic-location-ref"}
        job["target_only_location"] = self.receipt("location",loc)
        return job,tr,sr,loc

    def rebind_location(self, job, loc):
        loc["receipt_sha256"] = {k:v["sha256"] for k,v in job["receipts"].items()}
        job["target_only_location"] = self.receipt("location",loc)

    def test_target_only_positive_distinct_label(self):
        job,_,_,_ = self.make_target_only()
        row = self.run_cli([job])[0]
        self.assertEqual(row["status"],"SCOPED_EXACT_CLIP_TARGET_ONLY_MACHINE_AGREEMENT")
        self.assertEqual(row["agreement"],"neutralword")
        self.assertEqual(row["machine_readings"]["tiny"]["target_word_sec"],[102,103])

    def test_target_only_number_unicode_decimal(self):
        job,_,_,_ = self.make_target_only(tiny="၃",scribe="3",value="3",kind="number")
        self.assertEqual(self.run_cli([job])[0]["status"],"SCOPED_EXACT_CLIP_TARGET_ONLY_MACHINE_AGREEMENT")

    def test_target_only_no_unpinned_fallback(self):
        job,_,_,_ = self.make_target_only()
        job.pop("target_only_location")
        self.assertEqual(self.run_cli([job])[0]["status"],"HOLD")

    def test_target_only_wrong_location_sha(self):
        job,_,_,loc = self.make_target_only()
        self.receipt("location",dict(loc,target_word_window_sec=[101,104]))
        self.assertEqual(self.run_cli([job])[0]["reason"],"RECEIPT_SHA_MISMATCH")

    def test_target_only_wrong_location_source(self):
        job,_,_,loc = self.make_target_only()
        loc["source_sha256"]=PCM
        self.rebind_location(job,loc)
        self.assertEqual(self.run_cli([job])[0]["reason"],"TARGET_ONLY_LOCATION_PIN_MISMATCH")

    def test_target_only_contextual_not_exact(self):
        job,_,_,_ = self.make_target_only(exact=False)
        self.assertEqual(self.run_cli([job])[0]["reason"],"TARGET_ONLY_REQUIRES_EXACT_PHYSICAL_CLIP")

    def test_target_only_broad_or_wrong_time(self):
        job,_,_,_ = self.make_target_only(window=[100,108])
        self.assertEqual(self.run_cli([job])[0]["reason"],"TARGET_ONLY_LOCATION_NOT_NARROW")
        job,_,_,_ = self.make_target_only(window=[104,105])
        self.assertEqual(self.run_cli([job])[0]["status"],"HOLD")

    def test_target_only_substring_not_accepted(self):
        job,_,_,_ = self.make_target_only(tiny="notneutralword",scribe="notneutralword")
        self.assertEqual(self.run_cli([job])[0]["status"],"HOLD")
        job,_,_,_ = self.make_target_only(tiny="83",scribe="83",value="3",kind="number")
        self.assertEqual(self.run_cli([job])[0]["status"],"HOLD")

    def test_target_only_polarity_and_numeric_words_not_auto(self):
        job,_,_,_ = self.make_target_only(kind="polarity")
        self.assertEqual(self.run_cli([job])[0]["reason"],"TARGET_ONLY_VALUE_OR_KIND_NOT_PINNED")
        job,_,_,_ = self.make_target_only(tiny="ခြောက်",scribe="ခြောက်",value="ခြောက်",kind="number")
        self.assertEqual(self.run_cli([job])[0]["reason"],"TARGET_ONLY_NUMBER_REQUIRES_COMPLETE_DECIMAL")

    def test_target_only_disjoint_clocks(self):
        job,tr,sr,loc = self.make_target_only(window=[101,104])
        tr["words"]=[{"text":"neutralword","start":101,"end":101.5}]
        job["receipts"]["tiny"]=self.receipt("tiny",tr)
        self.rebind_location(job,loc)
        self.assertEqual(self.run_cli([job])[0]["reason"],"MACHINE_TARGET_WORD_TIME_DISAGREEMENT")

    def test_target_only_duplicate_owner_clip(self):
        job,_,_,_ = self.make_target_only()
        old=copy.deepcopy(job)
        old["target_id"]="old"
        old["target_locator"]="another spelling"
        old["owner_resolution"]="synthetic-owner"
        old.pop("target_only_location")
        self.assertIn("DUPLICATE_TARGET_ONLY_CLIP_SCOPE",self.run_cli([old,job],expect_code=2))

    def test_target_only_nested_hold_and_location_hold(self):
        job,tr,sr,loc = self.make_target_only()
        loc["privacy_hold"]=True
        self.rebind_location(job,loc)
        self.assertEqual(self.run_cli([job])[0]["reason"],"RECEIPT_HOLD_OR_UNSUPPORTED_PASS")
        loc.pop("privacy_hold")
        tr["privacy_hold"]=True
        job["receipts"]["tiny"]=self.receipt("tiny",tr)
        self.rebind_location(job,loc)
        self.assertEqual(self.run_cli([job])[0]["reason"],"RECEIPT_HOLD_OR_UNSUPPORTED_PASS")


    def test_target_only_duplicate_decimal_interval_representation(self):
        job,_,_,_ = self.make_target_only()
        old=copy.deepcopy(job)
        old["target_id"]="owner-old"
        old["target_locator"]="alternate locator"
        old["owner_resolution"]="synthetic-owner"
        old.pop("target_only_location")
        job["absolute_source_sec"]=[100.0,108.0]
        self.assertIn("DUPLICATE_TARGET_ONLY_CLIP_SCOPE",self.run_cli([old,job],expect_code=2))


if __name__ == "__main__":
    unittest.main()
