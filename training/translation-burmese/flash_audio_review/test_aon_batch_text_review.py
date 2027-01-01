import contextlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import aon_batch_text_review as q

class BatchTextQA(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.d=Path(self.temp.name);self.ref=self.d/"refs";self.ref.mkdir()
        (self.ref/"burmese_common_errors.tsv").write_text("misheard\tcandidate\nTEST\ttest\n")
        (self.ref/"pali_to_en.tsv").write_text("pali\ten\ntest\ttest\n")
        (self.ref/"pali_to_vi.tsv").write_text("pali\tvi\ntest\ttest\n")
        self.packet=self.d/"packet.txt"
        self.packet.write_text("SYNTHETIC TEST ONLY\n== P001 RAW ==\nTEST RAW text\n== P001 EN ==\nFive bowls.\n== P001 VI ==\nSix bowls.\n")
        self.m=self.d/"manifest.json"
        self.manifest={"talk_id":"9.999","allow_text_review":True,"allowed_spans":["P001"],"held_spans":["P002"],
                       "review_mode":"TRILANGUAGE"}
        self.save_manifest()
        self.out=self.d/"private-out"
        cap=io.StringIO();ctx=contextlib.redirect_stdout(cap);ctx.__enter__();self.addCleanup(ctx.__exit__,None,None,None)
    def save_manifest(self):
        self.manifest["packets"]=[{"path":self.packet.name,"sha256":q.sha(self.packet.read_bytes())}]
        q.write_json(self.m,self.manifest)
    def plan(self):return q.build_plan(self.m,self.ref,512)
    def result(self):
        checks={x:"PASS" for x in q.CHECKS};checks["polarity_numbers"]="FAIL"
        return {"talk_id":"9.999","span_id":"P001","audio_status":"NOT_CERTIFIED","decision":"RETURN_FOR_FIX","checks":checks,
           "issues":[{"type":"NUMBERS","severity":"HIGH","source_lang":"EN","source_anchor":"Five bowls.","target_lang":"VI","target_anchor":"Six bowls.","before":"Six","suggested_after":"Five","reason":"Synthetic number mismatch"}],"notes":""}
    def response(self,value=None):
        return {"metadata":{"key":"9.999:P001"},"response":{
              "candidates":[{"finishReason":"STOP","content":{"parts":[{"text":json.dumps(value or self.result())}]}}],
              "usageMetadata":{"promptTokenCount":100,"candidatesTokenCount":70,"thoughtsTokenCount":5}}}
    def test_plan_and_readback(self):
        p,b,s=self.plan();q.save_plan(self.out,p,b)
        pp,bb,ss=q.verify_plan_for_poll(self.out)
        self.assertEqual(pp["plan_sha256"],p["plan_sha256"])
        self.assertEqual(ss["9.999:P001"],s["P001"])
        self.assertEqual(p["requests"],1)
        self.assertEqual(len(b["batch"]["inputConfig"]["requests"]["requests"]),1)
        self.assertFalse("serviceTier" in b["batch"]["inputConfig"]["requests"]["requests"][0]["request"])
        self.assertTrue((self.out/"requests.jsonl").is_file())
    def test_thinking_option_pinned_and_bounded(self):
        p,b,_=self.plan()
        p2,b2,_=q.build_plan(self.m,self.ref,512,"LOW")
        self.assertNotEqual(p["plan_sha256"],p2["plan_sha256"])
        self.assertEqual(p2["thinking_level"],"LOW")
        self.assertEqual(b2["batch"]["inputConfig"]["requests"]["requests"][0]["request"]["generationConfig"]["thinkingConfig"]["thinkingLevel"],"LOW")
        with self.assertRaises(q.Block):q.build_plan(self.m,self.ref,512,"HIGH")
        with self.assertRaises(q.Block):q.build_plan(self.m,self.ref,4097,"MEDIUM")
    def test_packet_hash_drift(self):
        self.packet.write_text("changed")
        with self.assertRaises(q.Block):self.plan()
    def test_held_section_reject(self):
        with self.packet.open("a") as f:f.write("== P002 RAW ==\nprivate\n")
        self.save_manifest()
        with self.assertRaises(q.Block):self.plan()
    def test_duplicate_section_reject(self):
        with self.packet.open("a") as f:f.write("== P001 RAW ==\nagain\n")
        self.save_manifest()
        with self.assertRaises(q.Block):self.plan()
    def test_missing_language_reject(self):
        self.packet.write_text("== P001 RAW ==\nA\n== P001 EN ==\nB\n")
        self.save_manifest()
        with self.assertRaises(q.Block):self.plan()
    def test_scope_overlap_reject(self):
        self.manifest["held_spans"]=["P001"];self.save_manifest()
        with self.assertRaises(q.Block):self.plan()
    def test_permission_reject(self):
        self.manifest["allow_text_review"]=False;self.save_manifest()
        with self.assertRaises(q.Block):self.plan()
    def test_envi_only_must_have_no_raw(self):
        self.manifest["review_mode"]="ENVI_ONLY";self.save_manifest()
        with self.assertRaises(q.Block):self.plan()
        self.packet.write_text("== P001 EN ==\nFive bowls.\n== P001 VI ==\nSix bowls.\n")
        self.save_manifest()
        p,b,s=self.plan()
        v=self.result()
        with self.assertRaises(q.Block):q.validate_result(self.response(v),"9.999:P001",p,s["P001"])
        v["checks"]["source_fidelity"]="NA"
        self.assertEqual(q.validate_result(self.response(v),"9.999:P001",p,s["P001"])[0]["decision"],"RETURN_FOR_FIX")
    def test_exact_evidence_and_usage(self):
        p,b,s=self.plan();v,u=q.validate_result(self.response(),"9.999:P001",p,s["P001"])
        self.assertEqual(v["decision"],"RETURN_FOR_FIX")
        self.assertAlmostEqual(u["estimated_batch_usd"],100*q.INPUT_RATE+75*q.OUTPUT_RATE)
        self.assertFalse(u["billing_dashboard_verified"])
    def test_false_anchor_block(self):
        p,b,s=self.plan();v=self.result();v["issues"][0]["source_anchor"]="Invented"
        with self.assertRaises(q.Block):q.validate_result(self.response(v),"9.999:P001",p,s["P001"])
    def test_false_pass_block(self):
        p,b,s=self.plan();v=self.result();v["decision"]="PASS_TEXT_ONLY"
        with self.assertRaises(q.Block):q.validate_result(self.response(v),"9.999:P001",p,s["P001"])
    def test_wrong_id_block(self):
        p,b,s=self.plan();v=self.result();v["span_id"]="P002"
        with self.assertRaises(q.Block):q.validate_result(self.response(v),"9.999:P001",p,s["P001"])
    def test_rest_status(self):
        self.assertEqual(q.state_of({"metadata":{"state":"BATCH_STATE_SUCCEEDED"}}),"JOB_STATE_SUCCEEDED")
    def test_submit_unknown_never_resubmit(self):
        a=SimpleNamespace(out=self.out,manifest=self.m,reference_dir=self.ref,max_output_tokens=512,
                          max_requests=1,max_total_tokens=100000,max_usd=1.0,approve_batch=True,count_tokens=False)
        with patch.dict(os.environ,{"GEMINI_API_KEY":"synthetic"}),patch.object(q,"find_existing",return_value=None),patch.object(q,"request",side_effect=q.Block("uncertain")) as call:
            with self.assertRaises(q.Block):q.submit(a)
            self.assertEqual(call.call_count,1)
            self.assertEqual(q.read_json(self.out/"state.json")["status"],"STARTED_UNKNOWN")
            with self.assertRaises(q.Block):q.submit(a)
            self.assertEqual(call.call_count,1)
    def test_cap_prevents_generation(self):
        a=SimpleNamespace(out=self.out,manifest=self.m,reference_dir=self.ref,max_output_tokens=512,
                          max_requests=1,max_total_tokens=1,max_usd=0.000001,approve_batch=True,count_tokens=False)
        with patch.dict(os.environ,{"GEMINI_API_KEY":"synthetic"}),patch.object(q,"find_existing",return_value=None),patch.object(q,"request",side_effect=AssertionError("must not send")):
            with self.assertRaises(q.Block):q.submit(a)
            self.assertFalse((self.out/"state.json").exists())
    def test_poll_only_receipts(self):
        p,b,s=self.plan();q.save_plan(self.out,p,b)
        provider={"name":"batches/synthetic", "metadata":{"state":"BATCH_STATE_SUCCEEDED","displayName":p["marker"]},
                  "response":{"output":{"inlinedResponses":{"inlinedResponses":[self.response()]}}}}
        with patch.dict(os.environ,{"GEMINI_API_KEY":"synthetic"}),patch.object(q,"find_existing",return_value=provider),patch.object(q,"request",return_value=provider) as call:
            self.assertEqual(q.poll(SimpleNamespace(out=self.out,poll_seconds=0)),0)
            call.assert_called_once_with("batches/synthetic","synthetic")
        self.assertEqual(q.read_json(self.out/"receipts"/"P001.json")["status"],"RETURN_FOR_FIX")
        self.assertEqual(q.read_json(self.out/"summary.json")["audio_status"],"NOT_CERTIFIED")
    def test_offline_compile_and_provider_pin(self):
        p,b,s=self.plan();q.save_plan(self.out,p,b)
        provider={"name":"batches/synthetic","metadata":{"state":"BATCH_STATE_SUCCEEDED","displayName":p["marker"]},
                  "response":{"output":{"inlinedResponses":{"inlinedResponses":[self.response()]}}}}
        raw=self.out/"provider_response.json";q.write_json(raw,provider)
        q.write_json(self.out/"state.json",{"name":provider["name"],"plan_sha256":p["plan_sha256"],
                      "provider_response_sha256":q.sha(raw.read_bytes())})
        with patch.object(q,"request",side_effect=AssertionError("network prohibited")):
            self.assertEqual(q.compile_output(self.out),0)
            self.assertTrue((self.out/"review_progress.csv").is_file())
            self.assertTrue((self.out/"candidate_findings.csv").is_file())
        provider["metadata"]["state"]="BATCH_STATE_FAILED";q.write_json(raw,provider)
        with self.assertRaises(q.Block):q.compile_output(self.out)

    def test_truncated_response_retains_usage_and_stays_hold(self):
        p,b,s=self.plan();q.save_plan(self.out,p,b)
        item=self.response()
        item["response"]["candidates"][0]["finishReason"]="MAX_TOKENS"
        item["response"]["candidates"][0]["content"]["parts"][0]["text"]='{"talk_id":'
        item["response"]["usageMetadata"]["totalTokenCount"]=175
        item["response"]["usageMetadata"]["serviceTier"]="standard"
        provider={"name":"batches/synthetic","metadata":{"state":"BATCH_STATE_SUCCEEDED","displayName":p["marker"]},
                  "response":{"output":{"inlinedResponses":{"inlinedResponses":[item]}}}}
        raw=self.out/"provider_response.json";q.write_json(raw,provider)
        q.write_json(self.out/"state.json",{"name":provider["name"],"plan_sha256":p["plan_sha256"],
                      "provider_response_sha256":q.sha(raw.read_bytes())})
        self.assertEqual(q.compile_output(self.out),0)
        receipt=q.read_json(self.out/"receipts"/"P001.json")
        self.assertEqual(receipt["status"],"HOLD_INVALID_MODEL_RESPONSE")
        self.assertEqual(receipt["provider_finish_reasons"],["MAX_TOKENS"])
        self.assertEqual(receipt["usage"]["computed_total_tokens"],175)
        self.assertNotIn("result",receipt)
        self.assertEqual(receipt["usage"]["reported_service_tier"],"standard")
        summary=q.read_json(self.out/"summary.json")
        self.assertEqual(summary["usage_known"],1);self.assertEqual(summary["total_tokens"],175)
        self.assertEqual(summary["provider_finish_reason_counts"],{"MAX_TOKENS":1})
        self.assertEqual(summary["model_status_counts"],{"HOLD_INVALID_MODEL_RESPONSE":1})
        self.assertAlmostEqual(summary["estimated_batch_usd"],100*q.INPUT_RATE+75*q.OUTPUT_RATE)
        self.assertEqual(summary["issues"],0)

    def test_invalid_anchor_still_retains_usage(self):
        p,b,s=self.plan();v=self.result();v["issues"][0]["source_anchor"]="not grounded"
        item=self.response(v)
        with self.assertRaises(q.Block):q.validate_result(item,"9.999:P001",p,s["P001"])
        usage,finish=q.response_metadata(item,"9.999:P001")
        self.assertEqual(finish,["STOP"]);self.assertEqual(usage["computed_total_tokens"],175)

    def test_usage_wrong_id_or_total_never_guess(self):
        item=self.response()
        self.assertEqual(q.response_metadata(item,"9.999:P002")[0]["status"],"UNKNOWN_USAGE")
        item["response"]["usageMetadata"]["totalTokenCount"]=99
        self.assertEqual(q.response_metadata(item,"9.999:P001")[0]["status"],"UNKNOWN_USAGE")
        self.assertEqual(q.response_metadata({"error":{"code":7}},"9.999:P001")[0]["status"],"UNKNOWN_USAGE")
    def test_plan_tamper_block(self):
        p,b,s=self.plan();q.save_plan(self.out,p,b)
        b["batch"]["inputConfig"]["requests"]["requests"][0]["request"]["contents"][0]["parts"][0]["text"]="tamper"
        q.write_json(self.out/"batch_request.json",b)
        with self.assertRaises(q.Block):q.verify_plan_for_poll(self.out)
if __name__=="__main__":unittest.main()
