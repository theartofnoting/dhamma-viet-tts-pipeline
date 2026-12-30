from aon_trello_checkpoint import *
import copy
def fixture():
 plan="a"*64
 state={"plan_sha256":plan,"records":{"b":{"status":"DRAFT_QA_PENDING"},"f":{"status":"QUEUED"}}}
 m={"schema":1,"scope_approved":True,"audience_verified":True,"plan_sha256":plan,"board_id":"1"*24,"lists":{k:str(i)*24 for i,k in enumerate(["pending","running","qa_pending","hold","done"],2)},"cards":{"b":"8"*24,"f":"9"*24}}
 positions={m["cards"]["b"]:m["lists"]["running"],m["cards"]["f"]:m["lists"]["pending"]}
 calls=[];flags={"private":True,"timeout":False}
 def mock(method,path,params):
    calls.append((method,path,params))
    kind,cid=path.strip("/").split("/")
    if kind=="boards":return {"id":cid,"closed":False,"prefs":{"permissionLevel":"private" if flags["private"] else "public"}}
    if kind=="lists":return {"id":cid,"idBoard":m["board_id"],"closed":False}
    if method=="PUT":
        assert set(params)=={"idList"};positions[cid]=params["idList"]
        if flags["timeout"]:raise TimeoutError()
    return {"id":cid,"idBoard":m["board_id"],"idList":positions[cid],"closed":False}
 def run(done=None):return sync_checkpoint(state,sh(canon(state)),plan,m,sh(canon(m)),mock,done)
 return state,m,positions,calls,flags,run
def puts(calls):return [c for c in calls if c[0]=="PUT"]
s,m,pos,c,f,run=fixture();assert run()["status"]=="SYNC_VERIFIED";assert len(puts(c))==1;assert pos[m["cards"]["b"]]==m["lists"]["qa_pending"];assert run()["status"]=="SYNC_VERIFIED";assert len(puts(c))==1
assert run(lambda task,r:True)["status"]=="SYNC_VERIFIED";assert pos[m["cards"]["b"]]==m["lists"]["done"];assert len(puts(c))==2
try:run();raise AssertionError("done regress")
except ValueError:pass
assert len(puts(c))==2
s,m,pos,c,f,run=fixture();f["timeout"]=True;assert run()["status"]=="SYNC_UNKNOWN_NO_REPLAY";assert len(puts(c))==1;assert run()["status"]=="SYNC_VERIFIED";assert len(puts(c))==1
s,m,pos,c,f,run=fixture();f["private"]=False
try:run();raise AssertionError("public board")
except ValueError:pass
assert not puts(c)
s,m,pos,c,f,run=fixture();m["cards"]["f"]=m["cards"]["b"]
try:run();raise AssertionError("duplicate card")
except ValueError:pass
assert not puts(c)
print("PASS 6: QA pending not done, repeat no PUT, verified QA done, no regression, timeout reconciled, private and mapping gates")
