"""AON scheduler v1. Private single-coordinator, no network at import.
The old Worker remains the Flex provider executor; a Batch adapter must use
the reviewed exact provider payload and save response bytes before settling.
No production authorization or payment is embedded in this module.
"""
import csv, datetime as dt, hashlib, io, json, os, re
from decimal import Decimal
from pathlib import Path
D=Decimal
TERMINAL={"DRAFT_QA_PENDING","OUTPUT_HOLD","FAILED_HOLD","EXCLUDED_HOLD"}
UNKNOWN={"INTENT","UNKNOWN_OUTCOME","UNKNOWN_USAGE","TIER_MISMATCH","SYNC_HOLD"}
ACTIVE={"BATCH_SUBMITTED"}
AUTH="APPROVED_EXISTING_KEY_BUDGET_REVIEWED_ENVI_ONLY"
HEX=re.compile(r"^[a-f0-9]{64}$")
def canonical(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
def digest(b): return hashlib.sha256(b).hexdigest()
def check(ok,msg):
    if not ok: raise ValueError(msg)
def money(x):
    n=D(str(x))
    check(n.is_finite() and n>=0,"bad budget quantity")
    return n
def utc():return dt.datetime.now(dt.timezone.utc).isoformat()
def iso(x):
    t=dt.datetime.fromisoformat(x)
    check(t.tzinfo is not None,"timezone required")
    return t
def valid_hash(s):return isinstance(s,str) and bool(HEX.fullmatch(s))
def artifact_ok(artifact,verify_artifact):
    return isinstance(artifact,dict) and valid_hash(artifact.get("sha256")) and type(artifact.get("bytes")) is int and artifact["bytes"]>0 and verify_artifact(artifact)
def validate_plan(p):
    check(p["schema"]==1 and p["authorization"]==AUTH and p["model"]=="gemini-3.8-flash","unapproved plan")
    check(p["project"] and p["coordinator"] and valid_hash(p["allowlist_sha256"]) and valid_hash(p["history_sha256"]) and valid_hash(p["rate_receipt_sha256"]),"missing immutable approval pins")
    check(iso(p["valid_until"])>iso(p["approved_at"]),"bad validity window")
    check(money(p["prior_vnd"])+sum((money(p["lane_caps"][x]) for x in ("flex","batch")),D(0))<=money(p["total_cap_vnd"]),"oversubscribed budget")
    seen=set(); jobs=set(); ids=set()
    for t in p["tasks"]:
        check(t["lane"] in ("flex","batch") and t["key"] not in seen and re.fullmatch(r"[A-Za-z0-9_.-]{1,150}",t["key"]),"bad task ownership")
        seen.add(t["key"])
        check(valid_hash(t["request_sha256"]) and len(t["groups"])>0 and money(t["reserve_vnd"])>0,"bad task reserve/request")
        if t["lane"]=="flex": check(len(t["groups"])==1,"Flex one exact group")
        for g in t["groups"]:
            check(g["job_name"] not in jobs and valid_hash(g["manifest_sha256"]) and valid_hash(g["source_sha256"]) and g["ids"] and g["eligibility"]=="EN_TEXT_QA_ELIGIBLE_FOR_PRIVATE_VI","ineligible or reused job")
            jobs.add(g["job_name"])
            for i in g["ids"]:
                k=(g["talk"],i)
                check(k not in ids,"cross-lane source overlap")
                ids.add(k)
    return p
def initial(plan,history,verify_group):
    validate_plan(plan)
    check(digest(canonical(history))==plan["history_sha256"],"history digest mismatch")
    blocked_jobs=set(history["attempted_job_names"])
    blocked_ids={tuple(x) for x in history["attempted_talk_ids"]}
    check(history["reconciled"] is True,"prior ledger not reconciled")
    for t in plan["tasks"]:
        for g in t["groups"]:
            check(g["job_name"] not in blocked_jobs and not blocked_ids.intersection((g["talk"],i) for i in g["ids"]),"historical attempt or overlap")
            check(verify_group(g,plan["allowlist_sha256"]),"independent EN gate mismatch")
    return {"schema":1,"plan_sha256":digest(canonical(plan)),"revision":0,"updated_utc":utc(),"records":{t["key"]:{"status":"QUEUED","amount_vnd":"0","lane":t["lane"]} for t in plan["tasks"]}}
def validate_state(plan,s):
    check(s["plan_sha256"]==digest(canonical(plan)),"plan changed")
    check(set(s["records"])=={t["key"] for t in plan["tasks"]},"state/task mismatch")
    for t in plan["tasks"]:
        r=s["records"][t["key"]]
        check(r["lane"]==t["lane"] and r["status"] in TERMINAL|UNKNOWN|ACTIVE|{"QUEUED"},"state ownership/status mismatch")
        n=money(r["amount_vnd"])
        if r["status"] in UNKNOWN|ACTIVE:check(n>=money(t["reserve_vnd"]),"lost unsettled reserve")
        if r["status"]=="QUEUED":check(n==0,"queued spend")
        if r["status"]=="BATCH_SUBMITTED":check(t["lane"]=="batch" and re.fullmatch(r"batches/[A-Za-z0-9_-]+",r["provider_name"]),"bad batch handle")
    return s
def status_csv(plan,s):
    o=io.StringIO(newline="")
    w=csv.writer(o,lineterminator="\n")
    w.writerow(["job_name","talk","ids","lane","status","amount_vnd_task_total_not_per_row","task_key","source_sha256","manifest_sha256","provider_name","artifact_sha256","updated_utc","next_action"])
    for t in plan["tasks"]:
        r=s["records"][t["key"]]
        action=("resume_one_exact_task" if r["status"]=="QUEUED" else "poll_existing_handle_only" if r["status"] in ACTIVE else "reconcile_no_replay" if r["status"] in UNKNOWN else "independent_QA" if r["status"]=="DRAFT_QA_PENDING" else "hold_no_replay")
        for g in t["groups"]:
            w.writerow([g["job_name"],g["talk"],"|".join(g["ids"]),t["lane"],r["status"],r["amount_vnd"],t["key"],g["source_sha256"],g["manifest_sha256"],r.get("provider_name",""),r.get("artifact",{}).get("sha256",""),s["updated_utc"],action])
    return o.getvalue().encode()
class FileStore:
    """Single designated writable runtime ONLY. Drive mkdir isn't a distributed mutex.
    Never clone this root or start a second coordinator. Stale lock requires
    operator confirmation the old runtime is stopped and all intents reconciled.
    """
    def __init__(self,root): self.root=Path(root);self.p=self.root/"scheduler.json";self.lock=self.root/"COORDINATOR_SINGLE_WRITER_LOCK"
    def acquire(self):
        self.root.mkdir(parents=True,exist_ok=True); self.lock.mkdir()
    def release(self):self.lock.rmdir()
    def load(self):return json.loads(self.p.read_bytes()) if self.p.exists() else None
    def _write(self,p,b):
        tmp=p.with_name(p.name+".tmp")
        with tmp.open("wb") as f:f.write(b);f.flush();os.fsync(f.fileno())
        tmp.replace(p);check(p.read_bytes()==b,"readback mismatch")
    def save(self,s,csv_bytes):
        self._write(self.p,canonical(s));self._write(self.root/"AON_STATUS_PRIVATE.csv",csv_bytes)
        self._write(self.root/"AON_HEARTBEAT_PRIVATE.json",canonical({"updated_utc":s["updated_utc"],"revision":s["revision"],"plan_sha256":s["plan_sha256"],"state_sha256":digest(canonical(s)),"csv_sha256":digest(csv_bytes),"counts":{x:sum(r["status"]==x for r in s["records"].values()) for x in sorted(TERMINAL|UNKNOWN|ACTIVE|{"QUEUED"})}}))
def run_cycle(plan,history,store,verify_group,verify_artifact,verify_authority,submit_batch,run_flex,poll_batch,now=utc,max_dispatch=2):
    """Actual public coordinator entry. Normally invoked repeatedly from one
    active Colab runtime. Poll is read-only. Batch start is async, Flex sync.
    No automatic retries of uncertain/terminal results or fallback to Standard.
    Adapter response must be a verified durable artifact and actual spend for
    terminal work; incomplete/mismatched response remains reserved/HOLD.
    Before network, authority callback must verify current project identity,
    rate/date, meter freshness, owner caps, prior reconciled receipts and request
    pins. An adapter must return only the exact approved request's response.
    """
    validate_plan(plan);check(type(max_dispatch) is int and 0<=max_dispatch<=2,"bounded cycle")
    store.acquire()
    try:
        s=store.load()
        if s is None:s=initial(plan,history,verify_group)
        else:validate_state(plan,s)
        def save():
            s["revision"]+=1;s["updated_utc"]=now();store.save(s,status_csv(plan,s))
        save()
        tasks={t["key"]:t for t in plan["tasks"]}
        # Existing async job may be collected without triggering new generation.
        for key,r in list(s["records"].items()):
            if r["status"]!="BATCH_SUBMITTED":continue
            t=tasks[key];check(verify_authority(plan,t,r,"POLL"),"poll project/auth mismatch")
            try:out=poll_batch(t,r["provider_name"])
            except Exception:continue # read-only polling may safely recur
            if out.get("status")=="PENDING":continue
            # Terminal collection is accepted only with exact durable result and settled amount.
            finish(t,r,out,verify_artifact);save()
        # Any unresolved submit, meter or usage uncertainty blocks fresh generation.
        if any(r["status"] in UNKNOWN for r in s["records"].values()):return s
        if iso(now())>iso(plan["valid_until"]):return s
        count=0
        for lane in ("batch","flex"):
            if count>=max_dispatch:break
            # One active async batch only; its remote work can overlap a Flex call.
            if lane=="batch" and any(r["status"] in ACTIVE and r["lane"]==lane for r in s["records"].values()):continue
            t=next((t for t in plan["tasks"] if t["lane"]==lane and s["records"][t["key"]]["status"]=="QUEUED"),None)
            if t is None:continue
            if not all(verify_group(g,plan["allowlist_sha256"]) for g in t["groups"]):raise ValueError("EN gate changed before dispatch")
            used=sum((money(r["amount_vnd"]) for r in s["records"].values()),D(0))
            lane_used=sum((money(r["amount_vnd"]) for r in s["records"].values() if r["lane"]==lane),D(0))
            reserve=money(t["reserve_vnd"])
            if lane_used+reserve>money(plan["lane_caps"][lane]) or money(plan["prior_vnd"])+used+reserve>money(plan["total_cap_vnd"]):continue
            r=s["records"][t["key"]]
            if not verify_authority(plan,t,r,"SUBMIT"):continue
            r.update(status="INTENT",amount_vnd=str(reserve),request_sha256=t["request_sha256"],intent_utc=now());save()
            try:out=(submit_batch(t) if lane=="batch" else run_flex(t))
            except Exception:r["status"]="UNKNOWN_OUTCOME";save();break
            if lane=="batch" and out.get("status")=="SUBMITTED" and re.fullmatch(r"batches/[A-Za-z0-9_-]+",out.get("provider_name","")) and out.get("request_sha256")==t["request_sha256"] and artifact_ok(out.get("artifact"),verify_artifact):
                r.update(status="BATCH_SUBMITTED",provider_name=out["provider_name"],artifact=out["artifact"]);save()
            else:finish(t,r,out,verify_artifact);save()
            count+=1
            if r["status"] in UNKNOWN:break
        return s
    finally:store.release()
def finish(t,r,out,verify_artifact):
    try:
        check(out.get("request_sha256")==t["request_sha256"],"request mismatch")
        check(out.get("groups_sha256")==digest(canonical(t["groups"])),"result group mapping mismatch")
        check(out["status"] in {"DRAFT_QA_PENDING","OUTPUT_HOLD","FAILED_HOLD"},"terminal status missing")
        check(out.get("lane")==t["lane"],"actual provider tier mismatch")
        check(artifact_ok(out.get("artifact"),verify_artifact),"missing raw response artifact")
        amount=money(out["amount_vnd"]);reserve=money(t["reserve_vnd"])
        if amount>reserve:r.update(status="TIER_MISMATCH",amount_vnd=str(amount),artifact=out["artifact"]);return
        r.update(status=out["status"],amount_vnd=str(amount),artifact=out["artifact"])
    except Exception:r["status"]="UNKNOWN_USAGE"
def existing_flex_adapter(A,Gate,root,post,expected_request_sha,expected_receipt):
    """Bridge existing reviewed worker. Gate must be built on immutable actual
    allowlist+reconciled old ledger; A budgets must already be configured and
    include the full historical ledger for its own lane. No retry/fallback here.
    The caller must verify exact output+receipt bytes and return scheduler result.
    """
    def run(t):
        p=Path(root)/"queue"/t["groups"][0]["job_name"]
        j=A.read(p)
        check(A.sha(p.read_bytes())==t["groups"][0]["manifest_sha256"],"Flex manifest mismatch")
        check(A.sha(A.canonical(A.request_body(j)))==t["request_sha256"]==expected_request_sha(t),"Flex request mismatch")
        w=Gate(root,post)
        r=w.run(authorize=A.AUTH,max_jobs=1,preflight_only=False,expected_job=p.name)
        check(len(r)==1,"missing existing worker receipt")
        return expected_receipt(t,r[0])
    return run

def run_active(plan,history,store,verify_group,verify_artifact,verify_authority,submit_batch,run_flex,poll_batch,now=utc,sleep=None,max_cycles=20,poll_seconds=60):
    """Bounded active consumer, not a keepalive; exit on empty or blocked work."""
    import time
    sleep=sleep or time.sleep
    check(type(max_cycles) is int and 1<=max_cycles<=120 and 30<=poll_seconds<=300,"bounded active runtime")
    prior=None
    for i in range(max_cycles):
        s=run_cycle(plan,history,store,verify_group,verify_artifact,verify_authority,submit_batch,run_flex,poll_batch,now)
        records=s["records"]
        if any(r["status"] in UNKNOWN for r in records.values()):return s
        active=any(r["status"] in ACTIVE for r in records.values())
        queued=any(r["status"]=="QUEUED" for r in records.values())
        if not active and not queued:return s
        if not active and records==prior:return s
        prior=json.loads(canonical(records))
        if active and i+1<max_cycles:sleep(poll_seconds)
    return s
