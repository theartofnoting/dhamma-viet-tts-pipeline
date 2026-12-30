"""Optional bounded Trello due-deadline companion for the staged AON coordinator.

A private board and its Running→HOLD due rule must already be verified. This
module does NOT create a credential, set board permissions, start work or
interpret a passed deadline as proof a runtime died. Never renew a stale or
unknown intent. Only the one live coordinator can renew its own verified task.
"""
import datetime as dt
from aon_trello_checkpoint import check, card, verify_board, validate_mapping, sh, canon

LIVE={"INTENT","BATCH_SUBMITTED"}

def iso(s):
    t=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
    check(t.tzinfo is not None,"timezone required")
    return t

def renew_running_deadline(state,state_sha,plan_sha,mapping,mapping_sha,task_key,transport,now_utc,verify_live_heartbeat,minutes=25):
    """Call after verified durable intent/current batch poll and Running card
    projection, before the real bounded provider wait. At most one renewal
    per 15 minutes; 25 min expiry leaves room for a 960-second Flex call.
    No API call if stale/unknown, card already HOLD, or authorization missing.
    transport is exact owner-authorized scoped callback; no real network here.
    """
    check(type(minutes) is int and 20<=minutes<=30,"bounded deadline")
    check(sh(canon(state))==state_sha and state["plan_sha256"]==plan_sha,"unverified checkpoint")
    m=validate_mapping(mapping,mapping_sha,plan_sha,state["records"])
    check(task_key in state["records"],"unknown task")
    r=state["records"][task_key]
    check(r["status"] in LIVE,"task not verified live")
    now=iso(now_utc)
    heartbeat=iso(state["updated_utc"])
    check(dt.timedelta(seconds=-60)<=now-heartbeat<=dt.timedelta(minutes=5),"stale heartbeat")
    check(verify_live_heartbeat(task_key,r,state_sha),"live provider intent/handle not confirmed")
    verify_board(transport,m)
    cid=m["cards"][task_key]
    path="/cards/"+cid
    def get():
        x=transport("GET",path,{"fields":"id,idBoard,idList,closed,due,dueComplete"})
        check(x.get("id")==cid and x.get("idBoard")==m["board_id"] and x.get("closed") is False and x.get("idList")==m["lists"]["running"],"card not exact Running scope; never undo HOLD")
        return x
    old=get()
    if old.get("due"):
        due=iso(old["due"])
        # A passed deadline requires a reconciliation by the operator/rule, not
        # a silent extension. Never suppress an already-triggered alert.
        check(due>now and old.get("dueComplete") is False,"expired/completed deadline; reconcile")
        if due-now>=dt.timedelta(minutes=minutes-15):
            return {"status":"UNCHANGED","due":old["due"]}
    new_due=(now+dt.timedelta(minutes=minutes)).astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
    try:
        transport("PUT",path,{"due":new_due,"dueComplete":"false"})
    except Exception:
        # Unknown outcome: one separate readback may reconcile. No blind replay.
        return {"status":"SYNC_UNKNOWN_NO_REPLAY"}
    try:
        new=get()
    except Exception:
        return {"status":"SYNC_UNKNOWN_NO_REPLAY"}
    check(new.get("dueComplete") is False and iso(new["due"])==iso(new_due),"deadline readback mismatch")
    return {"status":"RENEWED","due":new_due}
