"""Offline synthetic unit tests; no API or user data."""
import json,tempfile,unittest
from pathlib import Path
from decimal import Decimal
import datetime as dt
from aon_envi_drive_worker import *
class Response:
    def __init__(self,code=200,data=None,headers=None):self.status_code=code;self._data=data or {};self.headers=headers or {}
    def json(self):return self._data
def make_job(talk="1.001",ids=("P001","P002"),term="A neutral example."):
    s="\n".join(f"[{i} EN]\n{term} [UNCERTAIN: [not verified]] [ORIGINAL RECITATION — KEEP AUDIO]\n[{i} END]" for i in ids)
    return {"schema":1,"task":"EN_TO_VI","talk":talk,"source_text":s,"source_sha256":sha(s.encode()),"ids":list(ids),"glossary_vi":{},"expected_uncertain":len(ids),"expected_recitation":len(ids)}
def vi(j):return j["source_text"].replace(" EN]"," VI]").replace("A neutral example.","Một ví dụ trung tính.")
def response(j,tier="flex",text=None):
    return Response(data={"serviceTier":tier,"usageMetadata":{"promptTokenCount":90,"candidatesTokenCount":80,"thoughtsTokenCount":123},"candidates":[{"content":{"parts":[{"text":text or vi(j)}]},"finishReason":"STOP"}]})
class TestQueue(unittest.TestCase):
    def setUp(self):
        configure_budget("1000","130000","150000","27000")
        configure_inference("HIGH",28000)
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name);self.calls=[];self.j=make_job();self.gen=response(self.j)
        def fake(url,b,timeout):
            self.calls.append((url,b))
            if url.endswith(":countTokens"):return Response(data={"totalTokens":100})
            if isinstance(self.gen,Exception):raise self.gen
            return self.gen
        self.w=Worker(self.path,fake,lambda:dt.date(2026,12,30))
        self.p=self.add(self.j)
    def tearDown(self):self.tmp.cleanup()
    def add(self,j):
        p=self.path/"queue"/job_name(j);write(p,j);return p
    def test_dry_run_no_generation(self):
        r=self.w.run();self.assertEqual(len(self.calls),1);self.assertTrue(self.calls[0][0].endswith(":countTokens"));self.assertEqual(r[0]["input_tokens"],100);self.assertFalse(self.w.receipts())
    def test_correct_flex_high_success_and_resume(self):
        r=self.w.run(AUTH,preflight_only=False);self.assertEqual(len(self.calls),2)
        req=self.calls[-1][1];self.assertEqual(req["serviceTier"],"flex");self.assertEqual(req["generationConfig"]["thinkingConfig"]["thinkingLevel"],"HIGH");self.assertFalse(req["store"])
        self.assertEqual(r[0]["status"],"VI_TEXT_DRAFT_HOLD");self.assertEqual(Decimal(r[0]["amount_vnd"]),price(90,203))
        self.assertEqual(len(list((self.path/"results").glob("*.json"))),2)
        self.assertEqual(self.w.run(AUTH,preflight_only=False),[]);self.assertEqual(len(self.calls),2)
    def test_sha_tampering_before_count(self):
        self.j["source_text"]+="tamper";write(self.p,self.j)
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_overlap_before_count(self):
        self.add(make_job(ids=("P002","P003")))
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_historical_overlap(self):
        self.w.run(AUTH,preflight_only=False);self.p.unlink();self.add(make_job(ids=("P002","P003")));self.calls.clear()
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_marker_corruption(self):
        self.gen=response(self.j,text=vi(self.j).replace("[UNCERTAIN: [not verified]]","",1))
        r=self.w.run(AUTH,preflight_only=False)[0]
        self.assertEqual(r["status"],"OUTPUT_HOLD")
    def test_marker_moved_between_ids(self):
        s=vi(self.j).replace("[UNCERTAIN: [not verified]]","",1)
        # Preserve global order/count by moving a recitation+marker pair across boundary.
        s=s.replace("[P002 VI]\n","[P002 VI]\n[UNCERTAIN: [not verified]] ",1)
        self.assertFalse(qa_ok(self.j,qa(self.j,s)))
    def test_missing_privacy_gate(self):
        self.j["source_text"]=self.j["source_text"].replace("A neutral example.","[PRIVACY: private report]")
        self.j["source_sha256"]=sha(self.j["source_text"].encode());self.p.unlink();self.add(self.j)
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_no_burmese_script(self):
        self.j["source_text"]=self.j["source_text"].replace("A neutral example.","မြန်မာ")
        self.j["source_sha256"]=sha(self.j["source_text"].encode());self.p.unlink();self.add(self.j)
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_tier_mismatch_stops(self):
        self.gen=response(self.j,"standard");r=self.w.run(AUTH,preflight_only=False)[0]
        self.assertEqual(r["status"],"TIER_MISMATCH");self.add(make_job("1.002"));self.calls.clear()
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_rate_limit_and_no_retry(self):
        self.gen=Response(429,headers={"Retry-After":"120"});r=self.w.run(AUTH,preflight_only=False)[0]
        self.assertEqual(r["status"],"HTTP_HOLD_429");self.assertEqual(r["retry_after"],"120")
        self.add(make_job("1.002"));self.calls.clear()
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_timeout_unknown_no_retry(self):
        self.gen=TimeoutError();r=self.w.run(AUTH,preflight_only=False)[0]
        self.assertEqual(r["status"],"UNKNOWN_OUTCOME");self.assertGreater(Decimal(r["amount_vnd"]),0)
        self.add(make_job("1.002"));self.calls.clear()
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_budget_stops_after_count(self):
        n="JOB_1.099_P001-P001_abcdefgh1234.json";write(self.w.state/n,{"job_name":n,"talk":"1.099","ids":["P001"],"status":"VI_TEXT_DRAFT_HOLD","amount_vnd":"129999"})
        with self.assertRaises(ValueError):self.w.run(AUTH,preflight_only=False)
        self.assertEqual(len(self.calls),1)
    def test_expiry(self):
        self.w.now=lambda:dt.date(2027,1,1)
        with self.assertRaises(ValueError):self.w.run(AUTH,preflight_only=False)
        self.assertEqual(self.calls,[])
    def test_lock(self):
        self.w.lock.mkdir()
        with self.assertRaises(RuntimeError):self.w.run(AUTH,preflight_only=False)
        self.assertEqual(self.calls,[])
    def bare(self,mixed=False):
        self.p.unlink()
        j=make_job();s=j["source_text"]
        s=re.sub(r"\[(P\d{3}) (EN|END)\]",r"\1 \2",s)
        s=s.replace("[UNCERTAIN: [not verified]]","UNCERTAIN: not verified",1)
        s=s.replace("[ORIGINAL RECITATION — KEEP AUDIO]","ORIGINAL RECITATION — KEEP AUDIO",1)
        if not mixed:
            s=s.replace("[UNCERTAIN: [not verified]]","UNCERTAIN: not verified")
            s=s.replace("[ORIGINAL RECITATION — KEEP AUDIO]","ORIGINAL RECITATION — KEEP AUDIO")
        j.update(marker_style="BARE_PROVIDER",source_text=s,source_sha256=sha(s.encode()))
        self.j=j;self.p=self.add(j)
        rendered=re.sub(r"(?m)^(P\d{3}) EN$",r"[\1 VI]",s)
        rendered=re.sub(r"(?m)^(P\d{3}) END$",r"[\1 END]",rendered)
        return rendered.replace("A neutral example.","Một ví dụ trung tính.")
    def test_bare_provider_preserves_markers(self):
        text=self.bare();self.gen=response(self.j,text=text)
        r=self.w.run(AUTH,preflight_only=False)[0];self.assertEqual(r["status"],"VI_TEXT_DRAFT_HOLD")
        self.assertEqual(r["qa"]["marker_scope"],"SEMANTIC_MARKER_QA_HOLD")
    def test_bare_lost_marker(self):
        text=self.bare();self.gen=response(self.j,text=text.replace("UNCERTAIN:","",1))
        r=self.w.run(AUTH,preflight_only=False)[0];self.assertEqual(r["status"],"OUTPUT_HOLD")
    def test_mixed_bracket_and_bare(self):
        text=self.bare(mixed=True);self.gen=response(self.j,text=text)
        r=self.w.run(AUTH,preflight_only=False)[0];self.assertEqual(r["status"],"VI_TEXT_DRAFT_HOLD")
    def test_bare_standalone_label(self):
        text=self.bare()
        x=self.j["source_text"].replace("A neutral example. UNCERTAIN:","A neutral example.\nUNCERTAIN:",1)
        self.p.unlink();self.j.update(source_text=x,source_sha256=sha(x.encode()));self.p=self.add(self.j)
        out=re.sub(r"(?m)^(P\d{3}) EN$",r"[\1 VI]",x)
        out=re.sub(r"(?m)^(P\d{3}) END$",r"[\1 END]",out)
        out=out.replace("UNCERTAIN: not verified","UNCERTAIN: invented certainty",1)
        self.gen=response(self.j,text=out)
        self.assertEqual(self.w.run(AUTH,preflight_only=False)[0]["status"],"OUTPUT_HOLD")
    def test_bare_privacy_marker(self):
        self.bare();x=self.j["source_text"]+"\nPRIVACY: neutral placeholder"
        self.p.unlink();self.j.update(source_text=x,source_sha256=sha(x.encode()));self.p=self.add(self.j)
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_bare_missing_id(self):
        text=self.bare();self.gen=response(self.j,text=text.replace("[P002 VI]","[P009 VI]"))
        self.assertEqual(self.w.run(AUTH,preflight_only=False)[0]["status"],"OUTPUT_HOLD")
    def test_new_job_arrives_during_generation_and_empty_stops(self):
        new=make_job("1.002")
        original=self.w.post
        generated=[]
        def arriving(url,body,timeout):
            if not url.endswith(":generateContent"):return original(url,body,timeout)
            self.calls.append((url,body))
            generated.append(url)
            if len(generated)==1:
                self.add(new)
                return response(self.j)
            return response(new)
        self.w.post=arriving
        r=self.w.run(AUTH,max_jobs=10,preflight_only=False)
        self.assertEqual([x["talk"] for x in r],["1.001","1.002"])
        self.assertEqual([x["status"] for x in r],["VI_TEXT_DRAFT_HOLD","VI_TEXT_DRAFT_HOLD"])
        self.assertEqual(len(self.calls),4);self.assertEqual(len(generated),2)
        self.assertEqual(self.w.run(AUTH,max_jobs=10,preflight_only=False),[])
        self.assertEqual(len(self.calls),4)
    def test_pinned_pilot_only_one_despite_new_job(self):
        new=make_job("1.002");self.add(new)
        r=self.w.run(AUTH,max_jobs=10,preflight_only=False,expected_job=self.p.name)
        self.assertEqual(len(r),1);self.assertEqual(len(self.calls),2)
        self.assertEqual(len(self.w.receipts()),1)
    def masked(self):
        self.p.unlink()
        j=make_job();raw=j["source_text"].replace("[not verified]","[not verified မြန်မာ]",1)
        sanitized,mp=mask_marker_runs(raw)
        j.update(source_text=sanitized,source_sha256=sha(sanitized.encode()),original_source_sha256=sha(raw.encode()),marker_map=mp)
        self.j=j;self.p=self.add(j)
        return raw
    def test_myanmar_marker_roundtrip_no_raw_api(self):
        raw=self.masked();self.gen=response(self.j)
        r=self.w.run(AUTH,preflight_only=False)[0]
        self.assertEqual(r["status"],"VI_TEXT_DRAFT_HOLD")
        self.assertTrue(r["qa"]["masked_markers_restored_exact"])
        self.assertEqual(original_source(self.j),raw)
        for _,body in self.calls:
            self.assertIsNone(MYANMAR_RUN.search(json.dumps(body,ensure_ascii=False)))
            self.assertNotIn("marker_map",json.dumps(body))
        result=read(next((self.path/"results").glob("*_VI_PRIVATE.json")))
        self.assertIn("မြန်မာ",result["text"])
        self.assertEqual(result["original_source_sha256"],sha(raw.encode()))
    def test_tampered_map_source_identity(self):
        self.masked();self.j["marker_map"]["__AON_MRK_0001__"]="က"
        write(self.p,self.j)
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_provider_placeholder_lost(self):
        self.masked();self.gen=response(self.j,text=vi(self.j).replace("__AON_MRK_0001__",""))
        self.assertEqual(self.w.run(AUTH,preflight_only=False)[0]["status"],"OUTPUT_HOLD")
    def test_provider_placeholder_moved(self):
        self.masked();s=vi(self.j).replace("__AON_MRK_0001__","",1).replace("Một ví dụ trung tính.","Một ví dụ trung tính. __AON_MRK_0001__",1)
        self.gen=response(self.j,text=s)
        self.assertEqual(self.w.run(AUTH,preflight_only=False)[0]["status"],"OUTPUT_HOLD")
    def test_standalone_myanmar_mask_rejected(self):
        with self.assertRaises(ValueError):mask_marker_runs("Normal prose မြန်မာ [UNCERTAIN: x]")
    def test_masked_privacy_marker_rejected_before_count(self):
        self.masked();s=self.j["source_text"].replace("A neutral example.","[PRIVACY: neutral]")
        raw=restore_masked(s,self.j["marker_map"])
        self.p.unlink();self.j.update(source_text=s,source_sha256=sha(s.encode()),original_source_sha256=sha(raw.encode()));self.p=self.add(self.j)
        with self.assertRaises(ValueError):self.w.run()
        self.assertEqual(self.calls,[])
    def test_empty_body_with_no_markers(self):
        j=make_job(ids=("P001",));s="[P001 EN]\nEnglish source prose.\n[P001 END]"
        self.p.unlink();j.update(source_text=s,source_sha256=sha(s.encode()),expected_uncertain=0,expected_recitation=0);self.j=j;self.p=self.add(j)
        self.gen=response(j,text="[P001 VI]\n[P001 END]")
        self.assertEqual(self.w.run(AUTH,preflight_only=False)[0]["status"],"OUTPUT_HOLD")
    def test_marker_only_when_source_has_prose(self):
        self.gen=response(self.j,text=vi(self.j).replace("Một ví dụ trung tính. ",""))
        r=self.w.run(AUTH,preflight_only=False)[0]
        self.assertEqual(r["status"],"OUTPUT_HOLD");self.assertFalse(r["qa"]["nonmarker_body_present_by_id"])
    def test_extra_text_outside_blocks(self):
        self.gen=response(self.j,text="Extra preamble\n"+vi(self.j))
        self.assertEqual(self.w.run(AUTH,preflight_only=False)[0]["status"],"OUTPUT_HOLD")
    def test_valid_marker_only_source(self):
        self.p.unlink();j=make_job(ids=("P001",));s=j["source_text"].replace("A neutral example. ","")
        j.update(source_text=s,source_sha256=sha(s.encode()));self.j=j;self.p=self.add(j);self.gen=response(j)
        self.assertEqual(self.w.run(AUTH,preflight_only=False)[0]["status"],"VI_TEXT_DRAFT_HOLD")
    def test_expiry_crossed_during_count(self):
        old=self.w.post
        def date_changes(url,b,timeout):
            r=old(url,b,timeout)
            if url.endswith(":countTokens"):self.w.now=lambda:dt.date(2027,1,1)
            return r
        self.w.post=date_changes
        with self.assertRaises(ValueError):self.w.run(AUTH,preflight_only=False)
        self.assertEqual(len(self.calls),1)
    def test_explicit_medium_flex_budget_and_receipt(self):
        configure_inference("MEDIUM",20000)
        r=self.w.run(AUTH,preflight_only=False)[0]
        self.assertEqual(r["status"],"VI_TEXT_DRAFT_HOLD")
        req=self.calls[-1][1]
        self.assertEqual(req["serviceTier"],"flex")
        self.assertEqual(req["generationConfig"]["thinkingConfig"]["thinkingLevel"],"MEDIUM")
        self.assertEqual(req["generationConfig"]["maxOutputTokens"],20000)
        self.assertEqual(r["preflight"]["thinking_level"],"MEDIUM")
        self.assertEqual(r["preflight"]["service_tier"],"flex")
        self.assertEqual(Decimal(r["preflight"]["conservative_reserved_vnd"]),price(100,20000,"unknown"))
    def test_reject_unapproved_thinking_cap(self):
        for level,cap in [("LOW",20000),("MEDIUM",28000),("HIGH",20000),("STANDARD",20000)]:
            with self.assertRaises(ValueError):configure_inference(level,cap)
        self.assertEqual(request_body(self.j)["generationConfig"]["thinkingConfig"]["thinkingLevel"],"HIGH")
        self.assertEqual(request_body(self.j)["generationConfig"]["maxOutputTokens"],28000)
    def test_prior_output_hold_counts_against_medium_budget(self):
        n="JOB_1.099_P001-P001_abcdefgh1234.json"
        write(self.w.state/n,{"job_name":n,"talk":"1.099","ids":["P001"],"status":"OUTPUT_HOLD","amount_vnd":"129999"})
        configure_inference("MEDIUM",20000)
        with self.assertRaises(ValueError):self.w.run(AUTH,preflight_only=False)
        self.assertEqual(len(self.calls),1)
    def test_level_change_after_preflight_blocked(self):
        R=self.w.preflight(self.p,self.j)
        configure_inference("MEDIUM",20000)
        with self.assertRaises(ValueError):self.w.one(self.p,self.j,R)
        self.assertEqual(len(self.calls),1)
    def test_no_authorization(self):
        with self.assertRaises(ValueError):self.w.run(preflight_only=False)
        self.assertEqual(self.calls,[])
if __name__=="__main__":unittest.main(verbosity=2)
