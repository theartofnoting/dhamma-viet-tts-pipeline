import json
import tempfile
from pathlib import Path
import unittest
from aon_batch_text_review import Block,sha,write_json,read_json,private_csv
import compile_text_batch_waves as w

class Waves(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.out=self.root/"combined";self.m=self.root/"waves.json"
        self.a=self.wave("one","P001","a"*64,True)
        self.b=self.wave("two","P002","b"*64,False)
        self.write([self.a,self.b])
    def wave(self,name,span,digest,usage_known):
        p=self.root/name;p.mkdir();issue={"type":"NUMBERS","severity":"HIGH","source_lang":"EN","source_anchor":"Five bowls.","target_lang":"VI","target_anchor":"Six bowls.","before":"Six","suggested_after":"Five","reason":"Mismatch"}
        usage={"prompt_tokens":10,"output_tokens":2,"thinking_tokens":1,"estimated_batch_usd":0.00001875} if usage_known else {"status":"UNKNOWN_USAGE"}
        receipt={"talk_id":"9.999","span_id":span,"plan_sha256":digest,"status":"RETURN_FOR_FIX","audio_status":"NOT_CERTIFIED",
                 "input_pins":{"request_sha256":"c"*64},"result":{"issues":[issue]},"usage":usage}
        r=p/"receipts"/(span+".json");write_json(r,receipt)
        progress={"talk_id":"9.999","span_id":span,"review_mode":"ENVI_ONLY","text_status":"RETURN_FOR_FIX","issues":1,
                  "audio_status":"NOT_CERTIFIED","request_sha256":"c"*64,"receipt_sha256":sha(r.read_bytes()),
                  "receipt":"receipts/"+span+".json","independent_review":"REQUIRED","estimated_batch_usd":0.00001875 if usage_known else ""}
        finding={"talk_id":"9.999","span_id":span,**issue,"decision":"RETURN_FOR_FIX","receipt":progress["receipt"],"independent_review":"REQUIRED"}
        private_csv(p/"review_progress.csv",w.PROGRESS_FIELDS,[progress]);private_csv(p/"candidate_findings.csv",w.FINDING_FIELDS,[finding])
        summary={"plan_sha256":digest,"status":"MODEL_SCREEN_COMPLETE_NOT_RELEASE","audio_status":"NOT_CERTIFIED","requests":1,"issues":1,
                 "usage_known":int(usage_known),"estimated_batch_usd":0.00001875 if usage_known else None,
                 "compiled_sha256":{n:sha((p/n).read_bytes()) for n in ("review_progress.csv","candidate_findings.csv")}}
        write_json(p/"summary.json",summary)
        return {"path":name,"plan_sha256":digest,"summary_sha256":sha((p/"summary.json").read_bytes())}
    def write(self,items,prior=None):
        data={"waves":items}
        if prior:data["prior_accepted"]=prior
        write_json(self.m,data)
    def test_join_and_unknown_usage(self):
        s=w.compile_waves(self.m,self.out)
        self.assertEqual(s["spans"],2);self.assertEqual(s["usage_known"],1)
        self.assertIsNone(s["estimated_batch_usd"]);self.assertEqual(s["known_cost_subtotal_usd"],"0.00001875")
        self.assertEqual(s["issues"],2);self.assertEqual(s["audio_status"],"NOT_CERTIFIED")
        self.assertEqual(s["prior_comparison_status"],"NOT_COMPARED_NO_PRIOR_INPUT")
        self.assertIsNone(s["prior_conflicts"]);self.assertIsNone(s["prior_input_sha256"])
        self.assertIsNone(s["prior_no_match"]);self.assertEqual(s["prior_not_compared"],2)
        rows=w.csv_read(self.out/"combined_candidate_findings.csv",["prior_comparison"])
        self.assertTrue(all(r["prior_comparison"]=="NOT_COMPARED_NO_PRIOR_INPUT" for r in rows))
    def test_all_known(self):
        self.write([self.a]);s=w.compile_waves(self.m,self.out)
        self.assertEqual(s["prompt_tokens"],10);self.assertEqual(s["estimated_batch_usd"],"0.00001875")
    def test_overlap_block(self):
        c=self.wave("three","P001","d"*64,True);self.write([self.a,c])
        with self.assertRaises(Block):w.compile_waves(self.m,self.out)
    def test_csv_hash_block(self):
        (self.root/"one"/"review_progress.csv").write_text("tampered")
        with self.assertRaises(Block):w.compile_waves(self.m,self.out)
    def test_prior_conflict(self):
        p=self.root/"prior.csv"
        private_csv(p,w.PRIOR_FIELDS,[{"talk_id":"9.999","span_id":"P001","target_lang":"VI","before":"Six","after":"Four"}])
        self.write([self.a,self.b],{"path":"prior.csv","sha256":sha(p.read_bytes())})
        s=w.compile_waves(self.m,self.out)
        self.assertEqual(s["prior_conflicts"],1);self.assertEqual(s["prior_no_match"],1)
        self.assertEqual(s["prior_input_rows"],1);self.assertEqual(s["prior_input_sha256"],sha(p.read_bytes()))
        self.assertEqual(s["prior_compared_findings"],2)
        rows=w.csv_read(self.out/"combined_candidate_findings.csv",["prior_comparison"])
        self.assertEqual([r["prior_comparison"] for r in rows],["CONFLICT_PRIOR_ACCEPTED_DELTA","COMPARED_NO_MATCH"])
    def test_prior_missing_pin_block(self):
        p=self.root/"prior.csv";private_csv(p,w.PRIOR_FIELDS,[])
        self.write([self.a],{"path":"prior.csv"})
        with self.assertRaises(Block):w.compile_waves(self.m,self.out)
    def test_prior_pin_mismatch_block(self):
        p=self.root/"prior.csv";private_csv(p,w.PRIOR_FIELDS,[])
        self.write([self.a],{"path":"prior.csv","sha256":"0"*64})
        with self.assertRaises(Block):w.compile_waves(self.m,self.out)
    def test_empty_pinned_prior_means_compared_no_match(self):
        p=self.root/"prior.csv";private_csv(p,w.PRIOR_FIELDS,[])
        self.write([self.a],{"path":"prior.csv","sha256":sha(p.read_bytes())})
        s=w.compile_waves(self.m,self.out)
        self.assertEqual(s["prior_comparison_status"],"COMPARED_PINNED_PRIOR_INPUT")
        self.assertEqual(s["prior_conflicts"],0);self.assertEqual(s["prior_no_match"],1)
        self.assertEqual(s["prior_input_rows"],0);self.assertEqual(s["prior_compared_findings"],1)

if __name__=="__main__":unittest.main()
