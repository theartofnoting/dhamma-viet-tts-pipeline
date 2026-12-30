from aon_trello_deadline import *
id=lambda n:format(n,'024x')
p='1'*64
m={'schema':1,'scope_approved':True,'audience_verified':True,'plan_sha256':p,'board_id':id(1),'lists':dict(pending=id(2),running=id(3),qa_pending=id(4),hold=id(5),done=id(6)),'cards':{'task':id(7)}}
ms=sh(canon(m));state={'plan_sha256':p,'updated_utc':'2026-12-31T00:00:00Z','records':{'task':{'status':'BATCH_SUBMITTED'}}}
def scenario(card_list=None,old_due=None,timeout=False):
 card_state={'id':id(7),'idBoard':id(1),'idList':card_list or id(3),'closed':False,'due':old_due,'dueComplete':False}
 writes=[]
 def tx(method,path,params):
  if path.startswith('/boards/'):return {'id':id(1),'closed':False,'prefs':{'permissionLevel':'private'}}
  if path.startswith('/lists/'):return {'id':path.split('/')[-1],'idBoard':id(1),'closed':False}
  assert path=='/cards/'+id(7)
  if method=='PUT':
   writes.append(dict(params));card_state['due']=params['due']
   if timeout:raise TimeoutError()
  return dict(card_state)
 def run(s=state,live=True,now='2026-12-31T00:00:00Z'):
  return renew_running_deadline(s,sh(canon(s)),p,m,ms,'task',tx,now,lambda *a:live)
 return run,writes
r,w=scenario();assert r()['status']=='RENEWED' and len(w)==1;assert r()['status']=='UNCHANGED' and len(w)==1
r,w=scenario(old_due='2026-12-31T00:04:00Z');assert r()['status']=='RENEWED' and len(w)==1
r,w=scenario(timeout=True);assert r()['status']=='SYNC_UNKNOWN_NO_REPLAY' and len(w)==1
for case in ('hold','expired','stale','no_live','terminal'):
 r,w=scenario(card_list=id(5) if case=='hold' else None,old_due='2026-12-30T23:59:00Z' if case=='expired' else None)
 s=state if case!='terminal' else {**state,'records':{'task':{'status':'DRAFT_QA_PENDING'}}}
 try:r(s,live=case!='no_live',now='2026-12-31T00:06:00Z' if case=='stale' else '2026-12-31T00:00:00Z');raise AssertionError(case)
 except ValueError:pass
 assert len(w)==0,case
print('PASS 8 deadline scenarios: assign, idempotency, renewal, timeout, HOLD, expired/stale, no live, terminal')
