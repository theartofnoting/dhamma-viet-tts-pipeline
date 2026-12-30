"""Offline AON private EN/VI assembly: immutable checked chunks, resumable backup.
No network, paid calls, acoustic/rights certification or publication. ONE writer.
Plan stays frozen; review-approved chunk checkpoints are append-only, separate.
"""
import argparse, hashlib, json, os, re, tempfile
from pathlib import Path
from contextlib import contextmanager

SHA=lambda b:hashlib.sha256(b).hexdigest()
def enc(s): return s.encode('utf-8')
def canon(d): return json.dumps(d,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
def need(ok,msg):
    if not ok: raise ValueError(msg)
def load(b): return json.loads(b)
def ids_valid(ids):
    return isinstance(ids,list) and bool(ids) and len(ids)==len(set(ids)) and all(re.fullmatch(r'P\d{3}',x) for x in ids)
def descriptor(root,path):
    p=Path(path).resolve();return {'path':str(p.relative_to(Path(root).resolve())), 'sha256':SHA(p.read_bytes())}
def immutable(p,b):
    """Single writer only. Sibling temporary + fsync + atomic rename + readback."""
    p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists():
        need(p.read_bytes()==b,'IMMUTABLE_CONFLICT '+p.name);return
    with tempfile.NamedTemporaryFile(dir=p.parent,prefix='.pending-',delete=False) as f:
        t=Path(f.name)
        try:
            f.write(b);f.flush();os.fsync(f.fileno())
            if p.exists():
                need(p.read_bytes()==b,'IMMUTABLE_CONFLICT '+p.name)
            else: os.replace(t,p)
        finally:
            if t.exists():t.unlink()
    need(p.read_bytes()==b,'READBACK_FAILED '+p.name)
def markers(s):
    out=[]
    for hit in re.finditer(r'\[(?:UNCERTAIN\b|ORIGINAL RECITATION\b|PRIVATE(?: REVIEW)?\b|PRIVACY\b)',s):
        start=hit.start();depth=0
        for i in range(start,len(s)):
            if s[i]=='[':depth+=1
            elif s[i]==']':
                depth-=1
                if depth==0:out.append(s[start:i+1]);break
        else:raise ValueError('UNCLOSED_MARKER')
    return out
def blocks(s,lang):
    # Preserve byte-exact body and spaces. Only separators may be one newline;
    # reject non-whitespace outside numbered blocks and any extra index markers.
    pattern=r'(?m)^\[(P\d{3}) '+lang+r'\][ \t]*\r?\n'
    endpat=lambda i:r'(?m)^\['+i+r' END\][ \t]*\r?$'
    starts=list(re.finditer(pattern,s)); need(bool(starts),'NO_BLOCKS')
    out=[];cursor=0
    for hit in starts:
        need(not s[cursor:hit.start()].strip(),'OUTSIDE_BLOCK_OR_OVERLAP')
        i=hit.group(1); end=re.compile(endpat(i)).search(s,hit.end())
        need(end is not None,'MISSING_END '+i)
        body=s[hit.end():end.start()]
        need(not re.search(r'(?m)^\[P\d{3} (?:EN|VI|END)\][ \t]*\r?$',body),'NESTED_INDEX '+i)
        need(bool(body.strip()) and bool(re.sub(r'\[[^\]\n]*\]','',body).strip()),'EMPTY_BODY '+i)
        block=s[hit.start():end.end()]
        out.append((i,block,markers(body)));cursor=end.end()
    need(not s[cursor:].strip(),'EXTRA_OUTPUT')
    need(ids_valid([i for i,_,_ in out]),'DUPLICATE_ID')
    return out
def join(bs):return '\n'.join(x[1] for x in bs)
def marker_by_id(bs):return [(i,m) for i,_,m in bs]
UNRESOLVED=re.compile(r'\[(?:PRIVACY|PRIVATE(?: REVIEW)?|GAP|HOLD)\b|\b(?:speaker unresolved|unresolved speaker|privacy hold|source gap|missing (?:chunk|paragraph|recitation)|unresolved (?:chant|role|privacy))\b',re.I)
def no_unresolved(s):
    need(not UNRESOLVED.search(s),'UNRESOLVED_PRIVACY_ROLE_CHANT_GAP')
def restore_mask(job, original, vi):
    mp=job.get('marker_map',{})
    need(isinstance(mp,dict),'BAD_MASK_MAP')
    masked=job['source_text']
    if not mp:
        need(not re.search(r'__AON_MRK_\d+__',masked+vi),'UNMAPPED_TOKEN')
        need(masked==original,'ORIGINAL_EN_MISMATCH')
        need(job.get('original_source_sha256',job['source_sha256'])==SHA(enc(original)),'ORIGINAL_EN_HASH_MISMATCH')
        return vi
    need(job.get('original_source_sha256')==SHA(enc(original)),'ORIGINAL_EN_HASH_MISMATCH')
    # Only marker contents may be masked. No body substitution, no unmatched or repeated token.
    need(set(re.findall(r'__AON_MRK_\d+__',masked))==set(mp),'UNMAPPED_SOURCE_TOKEN')
    need(set(re.findall(r'__AON_MRK_\d+__',vi))==set(mp),'UNMAPPED_VI_TOKEN')
    for token,raw in mp.items():
        need(re.fullmatch(r'__AON_MRK_\d+__',token) and isinstance(raw,str) and bool(raw),'BAD_MASK')
        need(masked.count(token)==vi.count(token)==1,'MASK_TOKEN_COUNT')
        need(sum(m.count(token) for m in markers(masked))==1 and sum(m.count(token) for m in markers(vi))==1,'MASK_OUTSIDE_MARKER')
        need(not re.search(r'__AON_MRK_\d+__',raw),'NESTED_MASK')
        masked=masked.replace(token,raw);vi=vi.replace(token,raw)
    need(masked==original,'MASK_NOT_REVERSIBLE')
    return vi

class Assembler:
    def __init__(self,root,plan_path,state,backup=None):
        self.root=Path(root).resolve(); self.plan_path=Path(plan_path).resolve()
        self.state=Path(state).resolve();self.backup=Path(backup).resolve() if backup else None
        self.plan_bytes=self.plan_path.read_bytes();self.plan=load(self.plan_bytes);self.plan_sha=SHA(self.plan_bytes)
        self.talk=self.plan.get('talk');self.expected=self.plan.get('expected_ids',[])
        need(self.plan.get('schema')==1 and isinstance(self.talk,str) and re.fullmatch(r'1\.\d{3}',self.talk),'BAD_PLAN')
        need(ids_valid(self.expected) and self.expected==[f'P{i:03d}' for i in range(1,len(self.expected)+1)],'EXPECTED_IDS_NOT_COMPLETE_ORDER')
        need(self.plan.get('source_text_only') is True,'PLAN_SCOPE_MISSING')
        self.groups=self.plan.get('groups',[]);need(isinstance(self.groups,list),'BAD_GROUPS')
        need([i for g in self.groups for i in g['ids']]==self.expected,'PLAN_GROUP_INTERVAL_MISMATCH')
        self.state.mkdir(parents=True,exist_ok=True)
        self.lock_path=self.state/'SINGLE_ASSEMBLER_LOCK'
    @contextmanager
    def lock(self):
        try:self.lock_path.mkdir()
        except FileExistsError:raise ValueError('ASSEMBLER_LOCK_EXISTS; reconcile interrupted writer')
        try:yield
        finally:self.lock_path.rmdir()
    def blob(self,desc,backup=True):
        need(isinstance(desc,dict) and re.fullmatch(r'[0-9a-f]{64}',desc.get('sha256','')),'BAD_DESCRIPTOR')
        path=(self.root/desc['path']).resolve()
        need(path.is_relative_to(self.root),'ARTIFACT_OUTSIDE_ROOT')
        store=self.backup/'blobs'/desc['sha256'] if self.backup else None
        if path.exists():
            b=path.read_bytes();need(SHA(b)==desc['sha256'],'HASH_MISMATCH '+path.name)
        else:
            need(store is not None and store.is_file(),'MISSING_ARTIFACT '+path.name);b=store.read_bytes()
            need(SHA(b)==desc['sha256'],'BACKUP_HASH_MISMATCH')
        if backup and store is not None:immutable(store,b)
        return b
    def init(self):
        lock=canon({'talk':self.talk,'plan_sha256':self.plan_sha})
        for d in [x for x in (self.backup,self.state) if x is not None]:
            immutable(d/'PLAN_LOCK_PRIVATE.json',lock)
            immutable(d/'PLAN_PRIVATE.json',self.plan_bytes)
        en=[]
        for s in self.plan['en_sources']:
            txt=self.blob(s).decode()
            # Optional exact header stripping is explicitly pinned and limited to before first ID.
            if 'header_sha256' in s:
                m=re.search(r'(?m)^\[P\d{3} EN\]',txt);need(m is not None,'NO_INDEX')
                need(SHA(enc(txt[:m.start()]))==s['header_sha256'],'HEADER_HASH_MISMATCH')
                txt=txt[m.start():]
            en+=blocks(txt,'EN')
        need([i for i,_,_ in en]==self.expected,'EN_FULL_IDS_MISMATCH')
        self.en=en;self.byid={b[0]:b for b in en}
        return en
    def group_name(self,g):return g['ids'][0]+'-'+g['ids'][-1]
    def validate_group(self,g,ev):
        ids=g['ids']; original=join([self.byid[i] for i in ids])
        job=load(self.blob(g['job']))
        need(job.get('task')=='EN_TO_VI' and job.get('talk')==self.talk and job.get('ids')==ids,'WRONG_JOB_TALK_IDS')
        jsrc=job.get('source_text','');need(SHA(enc(jsrc))==job.get('source_sha256'),'JOB_SOURCE_HASH_MISMATCH')
        enb=blocks(jsrc,'EN');need([i for i,_,_ in enb]==ids,'JOB_IDS_MISMATCH')
        need(jsrc.count('[UNCERTAIN')==job.get('expected_uncertain') and jsrc.count('[ORIGINAL RECITATION')==job.get('expected_recitation'),'JOB_MARKER_COUNT')
        no_unresolved(original);no_unresolved(jsrc)
        # EN receipt must establish reviewed exact source; a descriptor name alone is insufficient.
        eq=load(self.blob(g['en_review']))
        need(eq.get('talk')==self.talk and eq.get('ids')==ids,'EN_REVIEW_IDS_MISMATCH')
        if eq.get('decision')=='EN_TEXT_QA_ELIGIBLE_FOR_PRIVATE_VI_DRAFT_ONLY':
            need(eq.get('english_source_sha256')==job['source_sha256'] and eq.get('job_sha256')==g['job']['sha256'] and eq.get('checks',{}).get('indexed_ids')==ids,'NATIVE_EN_REVIEW_HASH_MISMATCH')
            # Native review is source-text-only; missing exact clearance must not become a pass.
            need('no apparent private report' in eq.get('checks',{}).get('speaker_privacy',''),'NATIVE_EN_PRIVACY_NOT_CLEAR')
        else:
            need(eq.get('decision')=='EN_TEXT_QA_PRIVATE_PASS' and eq.get('original_source_sha256')==SHA(enc(original)) and eq.get('job_source_sha256')==job['source_sha256'] and eq.get('job_sha256')==g['job']['sha256'],'EN_REVIEW_NOT_APPROVED')
            need(eq.get('reviewer_role')=='INDEPENDENT' and eq.get('unresolved')==[],'EN_REVIEW_UNRESOLVED')
        r=load(self.blob(ev['result']))
        need(r.get('source_sha256')==job['source_sha256'],'VI_RESULT_SOURCE_MISMATCH')
        expected_job=Path(g['job']['path']).name
        need(r.get('job_name')==expected_job and r.get('talk',self.talk)==self.talk and r.get('ids',ids)==ids,'VI_RESULT_TALK_IDS_MISMATCH')
        need(r.get('status')=='VI_TEXT_DRAFT_HOLD','PROVIDER_OUTPUT_HOLD')
        need(r.get('finish',['STOP'])==['STOP'],'PROVIDER_NOT_STOP')
        vi=r.get('text','');vib=blocks(vi,'VI')
        need([i for i,_,_ in vib]==ids and marker_by_id(enb)==marker_by_id(vib),'PROVIDER_MARKER_OR_IDS_MISMATCH')
        # Original result stays immutable. Editorial candidate must be tied to before+after
        # bytes and the independent semantic QA receipt. Never trust provider self-QA alone.
        q=load(self.blob(ev['vi_review']))
        selected=vi
        if 'editorial' in ev:selected=self.blob(ev['editorial']).decode()
        if q.get('qa')=='PRIVATE_VI_SEMANTIC_FIDELITY_PASS_EDITORIAL_CORRECTED':
            need('editorial' in ev and q.get('source_artifact_sha256')==ev['result']['sha256'] and q.get('source_en_job_sha256')==g['job']['sha256'] and q.get('before_text_sha256')==SHA(enc(vi)) and q.get('after_text_sha256')==SHA(enc(selected)) and q.get('reversal_exact') is True,'NATIVE_EDITORIAL_RECEIPT_MISMATCH')
            # Reperform exact edit using offsets against previous provider bytes/text; no arbitrary rewrite.
            rebuilt=vi
            for c in q.get('changes',[]):
                offs=c['unicode_offsets_in_previous'];old=c['old'];new=c['new']
                need(bool(old) and offs==[m.start() for m in re.finditer(re.escape(old),rebuilt)] and len(offs)==c['count'],'EDITORIAL_CHANGE_OFFSET')
                rebuilt=rebuilt.replace(old,new)
            need(rebuilt==selected,'EDITORIAL_REPLAY_MISMATCH')
            # Native editorial audit predates generic independent-clearance schema. It is
            # evidence, not a blanket clearance: require explicit separate gate receipt.
            gate=load(self.blob(ev['clearance']))
        else:gate=q
        need(gate.get('decision')=='VI_TEXT_QA_PRIVATE_PASS' and gate.get('reviewer_role')=='INDEPENDENT','VI_REVIEW_NOT_INDEPENDENT_PASS')
        need(gate.get('talk')==self.talk and gate.get('ids')==ids and gate.get('job_source_sha256')==job['source_sha256'] and gate.get('original_source_sha256')==SHA(enc(original)) and gate.get('result_sha256')==ev['result']['sha256'] and gate.get('reviewed_text_sha256')==SHA(enc(selected)),'VI_REVIEW_HASH_OR_SCOPE_MISMATCH')
        need(gate.get('provider_finish')=='STOP','PROVIDER_FINISH_NOT_CERTIFIED')
        need(gate.get('unresolved')==[] and all(gate.get('checks',{}).get(k) is True for k in ('semantic_fidelity','privacy_text','speaker_roles_text','chant_markers','source_gaps','complete_output')),'UNRESOLVED_REVIEW_GATES')
        sb=blocks(selected,'VI');need([i for i,_,_ in sb]==ids and marker_by_id(enb)==marker_by_id(sb),'EDITORIAL_MARKER_OR_IDS_MISMATCH')
        restored=restore_mask(job,original,selected)
        rb=blocks(restored,'VI');need(marker_by_id([self.byid[i] for i in ids])==marker_by_id(rb),'RESTORED_MARKERS_MISMATCH')
        no_unresolved(restored)
        return rb
    def checkpoint(self,group_name,ev):
        with self.lock():
            self.init();matches=[g for g in self.groups if self.group_name(g)==group_name]
            need(len(matches)==1,'UNKNOWN_GROUP')
            g=matches[0];rb=self.validate_group(g,ev)
            c=canon({'talk':self.talk,'plan_sha256':self.plan_sha,'group':group_name,'ids':g['ids'],'evidence':ev,'restored_text_sha256':SHA(enc(join(rb)))})
            name='CHECKPOINT_'+group_name+'_PRIVATE.json'
            # Artifacts have already been copied/read back to content-addressed backup.
            if self.backup:immutable(self.backup/name,c)
            immutable(self.state/name,c)
            return load(c)
    def assemble(self):
        with self.lock():
            self.init(); missing=[]; blocked=[]; accepted=[]; vi=[]
            expected_names={'CHECKPOINT_'+self.group_name(g)+'_PRIVATE.json' for g in self.groups}
            for folder in [x for x in (self.state,self.backup) if x is not None]:
                need(not {f.name for f in folder.glob('CHECKPOINT_*_PRIVATE.json')}-expected_names,'EXTRA_CHECKPOINT')
            for g in self.groups:
                key=self.group_name(g);name='CHECKPOINT_'+key+'_PRIVATE.json';p=self.state/name;bp=self.backup/name if self.backup else None
                try:
                    if not p.exists() and bp and bp.exists():immutable(p,bp.read_bytes())
                    if not p.exists():missing+=g['ids'];continue
                    data=p.read_bytes()
                    if bp:immutable(bp,data)
                    c=load(data);need(c.get('talk')==self.talk and c.get('plan_sha256')==self.plan_sha and c.get('group')==key and c.get('ids')==g['ids'],'CHECKPOINT_SCOPE_MISMATCH')
                    rb=self.validate_group(g,c['evidence'])
                    need(c.get('restored_text_sha256')==SHA(enc(join(rb))),'CHECKPOINT_RESULT_CHANGED')
                    accepted.append({'group':key,'ids':g['ids'],'checkpoint_sha256':SHA(data)})
                    vi+=rb
                except (ValueError,KeyError,TypeError,OSError) as exc:blocked.append({'ids':g['ids'],'reason':str(exc)})
            report={'talk':self.talk,'plan_sha256':self.plan_sha,'expected_ids':self.expected,'accepted':accepted,'missing_ids':missing,'blocked_groups':blocked,'release':'HOLD_AUDIO_TIMESTAMPS_RIGHTS_PUBLICATION_NOT_CERTIFIED'}
            if missing or blocked or [i for i,_,_ in vi]!=self.expected:
                report['status']='HOLD_INCOMPLETE_OR_UNREVIEWED'
                b=canon(report)
                for d in [x for x in (self.backup,self.state) if x is not None]:immutable(d/('HOLD_'+SHA(b)[:16]+'_PRIVATE.json'),b)
                return report
            enb=enc(join(self.en)+'\n');vib=enc(join(vi)+'\n')
            report.update(status='ASSEMBLED_PRIVATE_TEXT_DRAFT_ONLY',EN_sha256=SHA(enb),VI_sha256=SHA(vib))
            b=canon(report)
            for d in [x for x in (self.backup,self.state) if x is not None]:
                # Receipt written last; restart after any individual write is idempotent.
                immutable(d/'EN_ASSEMBLED_PRIVATE.txt',enb);immutable(d/'VI_ASSEMBLED_PRIVATE.txt',vib);immutable(d/'ASSEMBLY_RECEIPT_PRIVATE.json',b)
            return report

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--plan',required=True);p.add_argument('--state',required=True);p.add_argument('--backup');p.add_argument('--group');p.add_argument('--evidence')
    a=p.parse_args();s=Assembler(a.root,a.plan,a.state,a.backup)
    try:
        if a.group:need(bool(a.evidence),'MISSING_EVIDENCE');s.checkpoint(a.group,load(Path(a.evidence).read_bytes()))
        r=s.assemble();print(json.dumps(r,ensure_ascii=False,indent=2));return 0 if r['status']=='ASSEMBLED_PRIVATE_TEXT_DRAFT_ONLY' else 2
    except (ValueError,KeyError,TypeError,OSError) as exc:print(json.dumps({'status':'HOLD_VALIDATION_ERROR','reason':str(exc)}));return 2
if __name__=='__main__':raise SystemExit(main())
