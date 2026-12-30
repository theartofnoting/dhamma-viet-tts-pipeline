from aon_scheduler_safe import *
import copy
from decimal import Decimal
def fixture():
 h={"attempted_job_names":[],"attempted_talk_ids":[],"reconciled":True}
 def g(t,p):return {"job_name":t+p,"talk":t,"ids":[p],"source_sha256":"1"*64,"manifest_sha256":"2"*64,"eligibility":"EN_TEXT_QA_ELIGIBLE_FOR_PRIVATE_VI"}
 p={"schema":1,"authorization":AUTH,"model":"gemini-3.8-flash","project":"SYNTHETIC","coordinator":"SYNTHETIC_SINGLE","allowlist_sha256":"3"*64,"history_sha256":digest(canonical(h)),"rate_receipt_sha256":"4"*64,"approved_at":"2026-12-30T00:00:00+00:00","valid_until":"2026-12-31T00:00:00+00:00","prior_vnd":"10","total_cap_vnd":"100","lane_caps":{"flex":"40","batch":"40"},"tasks":[{"key":"b","lane":"batch","groups":[g("1.001","P001"),g("1.001","P002")],"reserve_vnd":"30","request_sha256":"5"*64},{"key":"f","lane":"flex","groups":[g("1.002","P001")],"reserve_vnd":"20","request_sha256":"6"*64}]}
 return p,h
class MemoryStore:
 def __init__(self):self.state=None;self.locked=False;self.csv=None;self.saves=[]
 def acquire(self):check(not self.locked,"locked");self.locked=True
 def release(self):self.locked=False
 def load(self):return copy.deepcopy(self.state)
 def save(self,s,csv_bytes):
  self.state=copy.deepcopy(s);self.csv=csv_bytes;self.saves.append(copy.deepcopy(s))
def run_tests():
 passed=[]
 def scenario(case):
  p,h=fixture();m=MemoryStore();calls=[];a={"sha256":"7"*64,"bytes":20};pending=[True]
  def submit(t):
   check(m.state["records"][t["key"]]["status"]=="INTENT","missing durable intent");calls.append("submit")
   if case=="bad_submit":raise TimeoutError()
   return {"status":"SUBMITTED","provider_name":"batches/synthetic","request_sha256":t["request_sha256"],"artifact":a}
  def flex(t):
   check(m.state["records"][t["key"]]["status"]=="INTENT","missing durable intent");calls.append("flex")
   return {"status":"DRAFT_QA_PENDING","request_sha256":t["request_sha256"],"groups_sha256":digest(canonical(t["groups"])),"lane":"standard" if case=="wrong_tier" else "flex","amount_vnd":"5","artifact":a}
  def poll(t,name):
   calls.append("poll");check(name=="batches/synthetic","wrong handle")
   return {"status":"PENDING"} if pending[0] else {"status":"DRAFT_QA_PENDING","lane":"batch","request_sha256":t["request_sha256"],"groups_sha256":digest(canonical(t["groups"])),"amount_vnd":"9","artifact":a}
  def cycle():
   return run_cycle(p,h,m,lambda g,k:True,lambda x:x==a,lambda p,t,r,mode:case!="authority_block",submit,flex,poll,now=lambda:"2026-12-30T12:00:00+00:00")
  return p,h,m,calls,pending,cycle
 p,h,m,c,pending,cycle=scenario("happy")
 s=cycle();assert c==["submit","flex"] and s["records"]["b"]["status"]=="BATCH_SUBMITTED" and s["records"]["f"]["status"]=="DRAFT_QA_PENDING";passed.append("batch async overlaps flex")
 s=cycle();assert c==["submit","flex","poll"];pending[0]=False;s=cycle();assert c==["submit","flex","poll","poll"] and s["records"]["b"]["status"]=="DRAFT_QA_PENDING";s=cycle();assert len(c)==4;passed.append("resume polls handle never replays terminal")
 assert len(m.csv.decode().splitlines())==4 and "P001" in m.csv.decode() and "independent_QA" in m.csv.decode();passed.append("CSV per group")
 p,h,m,c,_,cycle=scenario("bad_submit");s=cycle();assert c==["submit"] and s["records"]["b"]["status"]=="UNKNOWN_OUTCOME" and s["records"]["b"]["amount_vnd"]=="30";s=cycle();assert c==["submit"];passed.append("timeout never retries, keeps reserve")
 p,h,m,c,_,cycle=scenario("wrong_tier");s=cycle();assert s["records"]["f"]["status"]=="UNKNOWN_USAGE" and s["records"]["f"]["amount_vnd"]=="20";s=cycle();assert c.count("flex")==1;passed.append("tier mismatch never replays")
 p,h,m,c,_,cycle=scenario("authority_block");s=cycle();assert not c;passed.append("auth block")
 p,h,m,c,_,cycle=scenario("happy");p["tasks"][1]["groups"][0]["talk"]="1.001"
 try:cycle();raise AssertionError("overlap passed")
 except ValueError:pass
 assert not c;passed.append("cross-lane overlap blocked")
 p,h,m,c,_,cycle=scenario("happy");h["attempted_job_names"]=["1.002P001"];p["history_sha256"]=digest(canonical(h))
 try:cycle();raise AssertionError("history passed")
 except ValueError:pass
 assert not c;passed.append("historical replay blocked")
 p,h,m,c,_,cycle=scenario("happy");p["tasks"][0]["reserve_vnd"]="41";s=cycle();assert c==["flex"];passed.append("lane reserve cap")
 p,h,m,c,_,cycle=scenario("happy");s=cycle();p["tasks"][0]["reserve_vnd"]="29"
 try:cycle();raise AssertionError("drift passed")
 except ValueError:pass
 assert c==["submit","flex"];passed.append("immutable plan drift blocked")
 p,h,m,c,pending,cycle=scenario("happy")
 s=cycle();pending[0]=False;s=cycle();assert s["records"]["b"]["status"]=="DRAFT_QA_PENDING"
 def fail(*a):raise AssertionError("unexpected call")
 s=run_active(p,h,m,lambda *a:True,lambda *a:True,lambda *a:True,fail,fail,fail,now=lambda:"2026-12-30T12:00:00+00:00",sleep=fail,max_cycles=2)
 assert all(r["status"]=="DRAFT_QA_PENDING" for r in s["records"].values());passed.append("active consumer exits terminal without idle")
 print("PASS",len(passed),passed)
run_tests()
