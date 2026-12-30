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
    def test_no_authorization(self):
        with self.assertRaises(ValueError):self.w.run(preflight_only=False)
        self.assertEqual(self.calls,[])
if __name__=="__main__":unittest.main(verbosity=2)
