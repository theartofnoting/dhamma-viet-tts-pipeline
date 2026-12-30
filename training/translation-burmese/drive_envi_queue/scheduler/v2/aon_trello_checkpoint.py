"""Private AON Trello status projection; no network at import.
Trello is not the queue authority: scheduler state + immutable approvals are.
This code never submits model work, creates cards, changes board sharing,
adds comments/descriptions, or moves unrecognized cards. No secrets on disk.
"""
import hashlib,json,re
from pathlib import Path
ID=re.compile(r"^[a-f0-9]{24}$")
def check(ok,msg):
    if not ok:raise ValueError(msg)
def sh(b):return hashlib.sha256(b).hexdigest()
def canon(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
def ident(x):return isinstance(x,str) and bool(ID.fullmatch(x))
STATUS={"QUEUED":"pending","INTENT":"running","BATCH_SUBMITTED":"running","DRAFT_QA_PENDING":"qa_pending","OUTPUT_HOLD":"hold","FAILED_HOLD":"hold","EXCLUDED_HOLD":"hold","UNKNOWN_OUTCOME":"hold","UNKNOWN_USAGE":"hold","TIER_MISMATCH":"hold","SYNC_HOLD":"hold"}
def load_checkpoint(root,plan_sha):
    root=Path(root)
    hb=json.loads((root/"AON_HEARTBEAT_PRIVATE.json").read_bytes())
    state=(root/"scheduler.json").read_bytes()
    csv=(root/"AON_STATUS_PRIVATE.csv").read_bytes()
    check(hb["plan_sha256"]==plan_sha and hb["state_sha256"]==sh(state) and hb["csv_sha256"]==sh(csv),"checkpoint incoherent")
    s=json.loads(state)
    check(s["plan_sha256"]==plan_sha and hb["revision"]==s["revision"] and hb["updated_utc"]==s["updated_utc"],"checkpoint identity mismatch")
    return s,hb["state_sha256"]
def validate_mapping(mapping,mapping_sha,plan_sha,task_keys):
    check(sh(canon(mapping))==mapping_sha,"mapping SHA mismatch")
    check(mapping["schema"]==1 and mapping["scope_approved"] is True and mapping["audience_verified"] is True and mapping["plan_sha256"]==plan_sha,"mapping unapproved or drift")
    check(ident(mapping["board_id"]),"bad board ID")
    lists=mapping["lists"];check(set(lists)=={"pending","running","qa_pending","hold","done"} and all(ident(v) for v in lists.values()) and len(set(lists.values()))==5,"bad list mapping")
    cards=mapping["cards"];check(set(cards)==set(task_keys) and all(ident(v) for v in cards.values()) and len(set(cards.values()))==len(cards),"card mapping duplicate/missing")
    return mapping
def transport_existing_secret(get_secret,key_name,token_name):
    """Only call after confirming the named pre-existing Colab secrets and
    authorized Trello board. get_secret is injected, e.g. existing userdata.get.
    No credential creation or storage; key/token not placed in query strings.
    """
    import requests
    k=get_secret(key_name);t=get_secret(token_name)
    check(isinstance(k,str) and isinstance(t,str) and re.fullmatch(r"[A-Za-z0-9_.-]+",k) and re.fullmatch(r"[A-Za-z0-9_.-]+",t),"existing credential missing or unsafe")
    session=requests.Session()
    headers={"Authorization":'OAuth oauth_consumer_key="'+k+'", oauth_token="'+t+'"',"Accept":"application/json"}
    def call(method,path,params):
        check(method in ("GET","PUT") and re.fullmatch(r"/(?:boards|lists|cards)/[a-f0-9]{24}",path),"unsupported route")
        try:r=session.request(method,"https://api.trello.com/1"+path,params=params,headers=headers,timeout=(10,20),allow_redirects=False)
        except requests.RequestException:raise RuntimeError("Trello transport unknown; reconcile by GET") from None
        if r.status_code!=200:raise RuntimeError("Trello HTTP "+str(r.status_code))
        try:return r.json()
        except ValueError:raise RuntimeError("Trello malformed response") from None
    return call
def verify_board(get,m):
    b=get("GET","/boards/"+m["board_id"],{"fields":"id,closed,prefs"})
    check(b.get("id")==m["board_id"] and b.get("closed") is False and b.get("prefs",{}).get("permissionLevel")=="private","board not exact private/open")
    for l in m["lists"].values():
        r=get("GET","/lists/"+l,{"fields":"id,idBoard,closed"})
        check(r.get("id")==l and r.get("idBoard")==m["board_id"] and r.get("closed") is False,"list not exact open board")
def card(get,m,cid):
    r=get("GET","/cards/"+cid,{"fields":"id,idBoard,idList,closed"})
    check(r.get("id")==cid and r.get("idBoard")==m["board_id"] and r.get("closed") is False and r.get("idList") in m["lists"].values(),"card scope changed")
    return r
def sync_checkpoint(state,state_sha,plan_sha,mapping,mapping_sha,transport,verify_independent_done=None):
    """Caller provides state from load_checkpoint or equivalent verified bytes.
    Independent-done callback returns True only for a durable QA receipt pinned
    to exact task/artifact; no public/audio acceptance implied.
    Any unexpected manual movement halts instead of overwriting.
    """
    check(sh(canon(state))==state_sha and state["plan_sha256"]==plan_sha,"unverified state")
    m=validate_mapping(mapping,mapping_sha,plan_sha,state["records"])
    verify_board(transport,m)
    lists=m["lists"]; report=[]
    allowed={"pending":{"pending"},"running":{"pending","running"},"qa_pending":{"pending","running","qa_pending"},"hold":{"pending","running","qa_pending","hold"},"done":{"qa_pending","done"}}
    for task,r in state["records"].items():
        check(r["status"] in STATUS,"unknown scheduler status")
        dest=STATUS[r["status"]]
        if dest=="qa_pending" and verify_independent_done is not None and verify_independent_done(task,r):
            dest="done"
        cid=m["cards"][task]; old=card(transport,m,cid)
        cur=next(k for k,v in lists.items() if v==old["idList"])
        if cur==dest:report.append({"task":task,"status":"UNCHANGED","list":dest});continue
        check(cur in allowed[dest],"unexpected manual or irreversible card transition")
        # Only idList is changed. No names, descriptions, content or secrets.
        try:
            transport("PUT","/cards/"+cid,{"idList":lists[dest]})
        except Exception:
            # PUT may have succeeded before timeout; do not blindly repeat.
            # One GET may reconcile on next scheduled read-only sync.
            return {"status":"SYNC_UNKNOWN_NO_REPLAY","task":task,"completed":report}
        # Always verify readback; if unavailable do not repeat same PUT.
        try:new=card(transport,m,cid)
        except Exception:return {"status":"SYNC_UNKNOWN_NO_REPLAY","task":task,"completed":report}
        check(new["idList"]==lists[dest],"card readback mismatch")
        report.append({"task":task,"status":"MOVED","list":dest})
    return {"status":"SYNC_VERIFIED","completed":report}
