import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import aon_flash_review as q

class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.raw="စစ်မှန်သောစာသားပထမပိုဒ်"
        self.en={"P001":"This is source English evidence."}
        self.vi={"P001":"Đây là bằng chứng tiếng Việt."}
        self.good={"talk_id":"1.999","chunk_id":"clip","clip_result":"OK","checks":{k:"PASS" for k in q.CHECKS},"spans":[{"span_id":"P001","coverage":"FULL","start_sec":0,"end_sec":3,"raw_anchor":self.raw,"heard_burmese":self.raw,"en_anchor":"source English evidence","vi_anchor":"bằng chứng tiếng Việt"}],"issues":[]}
    def verify(self,o):
        return q.validate_result(o,"1.999","clip",10,15,self.raw,self.en,self.vi,["P001"])
    def test_good_is_screen_only(self):
        self.assertEqual(self.verify(self.good),("MODEL_SCREEN_OK",["P001"]))
        self.assertEqual(self.good["spans"][0]["absolute_end_sec"],13)
    def test_wrong_talk(self):
        self.good["talk_id"]="1.998"
        with self.assertRaises(ValueError): self.verify(self.good)
    def test_missing_check(self):
        del self.good["checks"]["polarity"]
        with self.assertRaises(ValueError): self.verify(self.good)
    def test_invented_anchor(self):
        self.good["spans"][0]["raw_anchor"]="fake Burmese quote"
        with self.assertRaises(ValueError): self.verify(self.good)
    def test_out_of_bounds(self):
        self.good["spans"][0]["end_sec"]=9
        with self.assertRaises(ValueError): self.verify(self.good)
    def test_duplicate_span(self):
        self.good["spans"].append(self.good["spans"][0].copy())
        with self.assertRaises(ValueError): self.verify(self.good)
    def test_unknown_blocks(self):
        self.good["checks"]["speaker_privacy"]="UNKNOWN"
        self.assertEqual(self.verify(self.good)[0],"HOLD_REVIEW")
    def test_partial_blocks(self):
        self.good["spans"][0]["coverage"]="PARTIAL"
        self.assertEqual(self.verify(self.good),("HOLD_REVIEW",[]))
    def test_no_anchor_no_pass(self):
        self.good["spans"]=[]
        self.assertEqual(self.verify(self.good),("HOLD_REVIEW",[]))
    def test_bad_passage_ids(self):
        with self.assertRaises(ValueError): q.parse_draft("[P002 EN]\ntext\n[P002 END]","EN")
    def test_parser(self):
        self.assertEqual(q.parse_draft("heading\n[P001 EN]\nexact\n[P001 END]\n","EN"),{"P001":"exact"})
    def test_windows(self):
        self.assertEqual(list(q.windows(1240,600,5)),[(0,605),(595,1205),(1195,1240)])
    def test_payload_flex(self):
        body=q.payload("test",b"a",512,"MEDIUM")
        self.assertEqual(body["serviceTier"],"flex")
        self.assertEqual(body["generationConfig"]["maxOutputTokens"],512)
        self.assertIn("inlineData",body["contents"][0]["parts"][0])
    def test_source_mismatch_stops_without_calls(self):
        with tempfile.TemporaryDirectory() as td:
            r=Path(td); m=r/"manifest.json"; m.write_text(json.dumps([{"talk_id":"1.999","audio":"bad.mp3","raw":"none","en":"none","vi":"none","allow_audio_review":True,"source_mapping_verified":True}]))
            tasks,holds=q.plan(m,60,5); self.assertEqual(tasks,[]);self.assertEqual(holds[0]["status"],"HOLD_INPUT")
    def test_dry_run_never_calls_api(self):
        with tempfile.TemporaryDirectory() as td:
            r=Path(td); m=r/"manifest.json"; m.write_text("[]")
            from argparse import Namespace
            with patch.object(q,"post",side_effect=AssertionError("network disallowed")):
                self.assertEqual(q.run(Namespace(manifest=str(m),out=str(r/"out"),chunk_seconds=60,overlap=5,execute=False)),0)
            self.assertTrue((r/"out"/"review_progress.csv").exists())

if __name__=="__main__": unittest.main()

class NativeMixedTest(unittest.TestCase):
    def test_native_and_bracketed(self):
        from aon_flash_review import parse_draft
        self.assertEqual(list(parse_draft("P001 EN\ntext\nP001 END\n[P002 EN]\ntext\n[P002 END]\n","EN")),["P001","P002"])
