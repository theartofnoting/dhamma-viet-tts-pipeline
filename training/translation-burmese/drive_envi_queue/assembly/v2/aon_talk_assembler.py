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
    def verify_alternative_en(self,g,ev,job,original):
        """A frozen plan may predate EN QA; anchor the later exact independent
        snapshot in this immutable checkpoint, never granting a paid dispatch."""
        eq=load(self.blob(ev['en_review']))
        need(eq.get('schema')==1 and isinstance(eq.get('jobs'),list),'ALTERNATE_EN_REVIEW_SCHEMA')
        matches=[v for v in eq['jobs'] if v.get('job_name')==Path(g['job']['path']).name]
        need(len(matches)==1,'ALTERNATE_EN_REVIEW_NOT_UNIQUE')
        v=matches[0]
        need(v.get('manifest_sha256')==g['job']['sha256'] and v.get('source_sha256')==job['source_sha256'] and v.get('ids')==g['ids'] and v.get('text_eligible_ids')==g['ids'],'ALTERNATE_EN_REVIEW_HASH_OR_SCOPE')
        need(v.get('decision') in ('QA_ELIGIBLE_BUT_PRIOR_PAID_HOLD','EN_TEXT_QA_ELIGIBLE_FOR_PRIVATE_VI','VI_DRAFT_QA_PASS_NO_REPLAY') and v.get('audio_certified') is False and v.get('public_release') is False,'ALTERNATE_EN_REVIEW_NOT_TEXT_ELIGIBLE')
        need(re.fullmatch(r'[0-9a-f]{64}',v.get('burmese_sha256','')),'ALTERNATE_EN_SOURCE_MISSING')
        need(restore_mask(job,original,job['source_text'])==original,'ALTERNATE_SOURCE_NOT_EXACT')
        return v
    def edit_replay(self,base,changes):
        text=base
        for c in changes:
            old,new=c['old'],c['new']
            need(isinstance(old,str) and bool(old) and isinstance(new,str) and text.count(old)==c['count'],'ALTERNATE_EDIT_COUNT')
            if 'unicode_offsets_in_previous' in c:
                need(c['unicode_offsets_in_previous']==[m.start() for m in re.finditer(re.escape(old),text)],'ALTERNATE_EDIT_OFFSETS')
            text=text.replace(old,new)
        return text
    def private_alt_gate(self,g,ev,job,original,final,provenance):
        gate=load(self.blob(ev['clearance']))
        need(gate.get('decision')=='VI_TEXT_QA_PRIVATE_PASS' and gate.get('reviewer_role')=='INDEPENDENT' and gate.get('provenance')==provenance,'ALTERNATE_CLEARANCE_DECISION')
        need(gate.get('talk')==self.talk and gate.get('ids')==g['ids'] and gate.get('job_source_sha256')==job['source_sha256'] and gate.get('original_source_sha256')==SHA(enc(original)) and gate.get('reviewed_text_sha256')==SHA(enc(final)) and gate.get('independent_receipt_sha256')==ev['vi_review']['sha256'],'ALTERNATE_CLEARANCE_HASH_OR_SCOPE')
        need(gate.get('unresolved')==[] and all(gate.get('checks',{}).get(k) is True for k in ('semantic_fidelity','privacy_text','speaker_roles_text','chant_markers','source_gaps','complete_output')),'ALTERNATE_UNRESOLVED_REVIEW')
        need(gate.get('audio_certified') is False and gate.get('public_release') is False,'ALTERNATE_SCOPE_OVERCLAIM')
        return gate
    def check_final_alt(self,g,job,original,final,mode):
        fb=blocks(final,'VI');need([i for i,_,_ in fb]==g['ids'],'ALTERNATE_FINAL_IDS')
        if mode=='MASKED_JOB':
            need(marker_by_id(blocks(job['source_text'],'EN'))==marker_by_id(fb),'ALTERNATE_FINAL_MARKER_MISMATCH')
            final=restore_mask(job,original,final)
        else:
            need(mode=='ORIGINAL_RESTORED','ALT_MARKER_MODE')
            need(restore_mask(job,original,job['source_text'])==original,'ALTERNATE_SOURCE_MAP')
        rb=blocks(final,'VI')
        need(marker_by_id([self.byid[i] for i in g['ids']])==marker_by_id(rb),'ALTERNATE_RESTORED_MARKERS_MISMATCH')
        protected_aux=lambda bs:[(i,re.findall(r"\[(?:ASR repetitions|speaker's slip|speaker's repeat)[^\]\n]*\]",blk)) for i,blk,_ in bs]
        need(protected_aux([self.byid[i] for i in g['ids']])==protected_aux(rb),'ALTERNATE_AUX_MARKER_MISMATCH')
        no_unresolved(final)
        return rb
    def validate_internal(self,g,ev,job,original):
        source=self.verify_alternative_en(g,ev,job,original)
        candidate=self.blob(ev['candidate']).decode()
        author=load(self.blob(ev['candidate_receipt']))
        need(author.get('talk')==self.talk and author.get('ids')==g['ids'] and author.get('source_job_sha256')==g['job']['sha256'] and author.get('source_sha256')==job['source_sha256'] and author.get('VI_text_sha256')==SHA(enc(candidate)),'INTERNAL_AUTHOR_SOURCE_MISMATCH')
        need(author.get('paid_external_calls')==0 and author.get('source_modified') is False and author.get('existing_paid_artifacts_changed') is False,'INTERNAL_AUTHOR_PROVENANCE')
        formal=load(self.blob(ev['vi_review']))
        need(formal.get('scope')=='PRIVATE_INDEPENDENT_VI_TEXT_QA_INTERNAL_RECOVERY' and formal.get('decision')=='PASS_PRIVATE_VI_TEXT_FIDELITY_WITH_DETACHED_EDITS','INTERNAL_REVIEW_DECISION')
        need(formal.get('talk')==self.talk and formal.get('ids')==g['ids'] and formal.get('source_manifest_sha256')==g['job']['sha256'] and formal.get('source_sha256')==job['source_sha256'] and formal.get('source_bytes')==len(enc(job['source_text'])) and formal.get('recovered_burmese_sha256')==source['burmese_sha256'] and formal.get('candidate_sha256')==SHA(enc(candidate)) and formal.get('candidate_bytes')==len(enc(candidate)) and formal.get('candidate_prior_receipt_sha256')==ev['candidate_receipt']['sha256'],'INTERNAL_REVIEW_SOURCE_MISMATCH')
        need(formal.get('audio_certified') is False and formal.get('public_release') is False and formal.get('source_original_mutated') is False,'INTERNAL_REVIEW_SCOPE')
        marks=formal.get('marker_checks',{})
        need(marks.get('uncertain_total')==job['expected_uncertain'] and marks.get('uncertain_identical_by_id') is True and marks.get('recitation_lines_identical') is True and marks.get('missing_ids')==[] and marks.get('duplicate_ids')==[] and marks.get('myanmar_outside_markers')==0,'INTERNAL_REVIEW_MARKERS')
        base=blocks(candidate,'VI')
        need([i for i,_,_ in base]==g['ids'] and marker_by_id(blocks(job['source_text'],'EN'))==marker_by_id(base),'INTERNAL_CANDIDATE_MARKERS')
        paragraphs=formal.get('paragraphs',[])
        need([x['id'] for x in paragraphs]==g['ids'] and all(x.get('checks') and x.get('lines',0)>0 for x in paragraphs),'INTERNAL_INDEPENDENT_LINE_REVIEW')
        for (i,blk,_),r in zip(base,paragraphs):
            need(r['uncertain']==blk.count('[UNCERTAIN') and r['recit']==blk.count('[ORIGINAL RECITATION') and r['lines']==len(blk.splitlines())-2,'INTERNAL_REVIEW_SEGMENT_COUNTS')
        final=self.blob(ev['editorial']).decode()
        ed=formal.get('editorial',{})
        need(ed.get('sha256')==SHA(enc(final)) and ed.get('bytes')==len(enc(final)) and self.edit_replay(candidate,ed.get('replacements',[]))==final,'INTERNAL_EDITORIAL_REPLAY')
        gate=self.private_alt_gate(g,ev,job,original,final,'INTERNAL_RECOVERY_REVIEWED')
        need(gate.get('candidate_sha256')==SHA(enc(candidate)) and gate.get('candidate_receipt_sha256')==ev['candidate_receipt']['sha256'] and 'provider_finish' not in gate and gate.get('external_paid_calls')==0,'INTERNAL_GATE_NOT_PROVIDER')
        return self.check_final_alt(g,job,original,final,ev.get('marker_mode','MASKED_JOB'))
    def validate_split(self,g,ev,job,original):
        src=self.verify_alternative_en(g,ev,job,original)
        parent_path=Path(g['job']['path']).name
        formal=load(self.blob(ev['vi_review']))
        recon=load(self.blob(ev['reconciliation'])).get(parent_path,{})
        need(formal.get('scope')=='PRIVATE_INDEPENDENT_VI_SEMANTIC_QA_DETACHED_ASSEMBLY' and formal.get('talk')==self.talk and formal.get('parent_job')==parent_path and formal.get('parent_manifest_sha256')==g['job']['sha256'] and formal.get('parent_source_sha256')==job['source_sha256'] and formal.get('recovered_burmese_sha256')==src['burmese_sha256'],'SPLIT_PARENT_REVIEW_MISMATCH')
        need(recon.get('mode')=='EXHAUSTED_STANDARD_CHILDREN' and recon.get('independent_text_qa_pass') is True and recon.get('independent_review_receipt_sha256')==ev['vi_review']['sha256'],'SPLIT_EXHAUSTION_RECONCILIATION_MISMATCH')
        need(all(x in formal.get('provider_metadata_provenance','') for x in ('HTTP 200','STOP','Standard')),'SPLIT_PROVIDER_METADATA_PROVENANCE')
        for k in ('state_sha','summary_sha'):need(re.fullmatch(r'[0-9a-f]{64}',recon.get(k,'')),'SPLIT_EXHAUSTION_PROOF_MISSING')
        need([c['id'] for c in formal['children']]==[c['id'] for c in recon['children']]==[c['id'] for c in ev['children']]==g['ids'],'SPLIT_CHILD_IDS_ORDER')
        # Exact child source slices use original worker's separator-inclusive text,
        # not recomposed blocks; this preserves the first children's trailing LF.
        jsrc=job['source_text'];starts=list(re.finditer(r'(?m)^\[(P\d{3}) EN\]',jsrc))
        need([x.group(1) for x in starts]==g['ids'] and starts[0].start()==0,'SPLIT_SOURCE_ORDER')
        child_sources=[jsrc[x.start():starts[i+1].start() if i+1<len(starts) else len(jsrc)] for i,x in enumerate(starts)]
        final=self.blob(ev['merged']).decode()
        gate=self.private_alt_gate(g,ev,job,original,final,'EXHAUSTED_STANDARD_SPLIT_MERGED')
        need(gate.get('reconciliation_sha256')==ev['reconciliation']['sha256'] and gate.get('parent_provider_success') is False and gate.get('parent_exhaustion_confirmed') is True and [x['id'] for x in gate.get('provider_children',[])]==g['ids'],'SPLIT_GATE_PARENT_OR_CHILD_SCOPE')
        corrected=[]
        for c,rr,a,pg,csrc in zip(formal['children'],recon['children'],ev['children'],gate['provider_children'],child_sources):
            i=c['id']
            need(c.get('source_sha256')==SHA(enc(csrc)) and c.get('source_bytes')==len(enc(csrc)) and pg.get('source_sha256')==c['source_sha256'],'SPLIT_CHILD_SOURCE_MISMATCH '+i)
            need(pg.get('provider_http')==200 and pg.get('finish')=='STOP' and pg.get('tier')=='standard','SPLIT_CHILD_NOT_STOP '+i)
            for field,rf in [('provider_response','response_sha'),('provider_draft','draft_sha'),('settlement','settlement_sha')]:
                h=c[field]['sha256'];need(re.fullmatch(r'[0-9a-f]{64}',h) and rr.get(rf)==h and pg.get(rf)==h,'SPLIT_CHILD_PROVIDER_HASH '+i)
            provider=self.blob(a['provider_text']).decode();editorial=self.blob(a['editorial']).decode();child_review=load(self.blob(a['review']))
            need(c.get('checks') and c['companion']['sha256']==SHA(enc(provider)) and c['companion']['bytes']==len(enc(provider)) and c['editorial']['sha256']==SHA(enc(editorial)) and c['editorial']['bytes']==len(enc(editorial)),'SPLIT_CHILD_TEXT_HASH '+i)
            need(child_review.get('scope')=='PRIVATE_VI_SEMANTIC_FIDELITY_PASS_EDITORIAL_CORRECTED' and child_review.get('provider_text_sha256')==SHA(enc(provider)) and child_review.get('result_text_sha256')==SHA(enc(editorial)) and child_review.get('reversal_exact') is True,'SPLIT_CHILD_RECEIPT '+i)
            need(child_review.get('source_sha256',c['source_sha256'])==c['source_sha256'],'SPLIT_CHILD_REVIEW_SOURCE '+i)
            need(self.edit_replay(provider,child_review['changes'])==editorial and self.edit_replay(provider,c['editorial']['replacements'])==editorial,'SPLIT_CHILD_EDITORIAL_REPLAY '+i)
            original_child=[self.byid[i]]
            pb=blocks(provider,'VI');eb=blocks(editorial,'VI')
            need([x[0] for x in pb]==[i] and [x[0] for x in eb]==[i] and marker_by_id(original_child)==marker_by_id(pb)==marker_by_id(eb),'SPLIT_CHILD_MARKERS '+i)
            need(c['uncertain']==editorial.count('[UNCERTAIN') and c['recitation']==editorial.count('[ORIGINAL RECITATION') and child_review['uncertainty_unchanged']==c['uncertain'] and c['lines']==len(provider.splitlines())==len(editorial.splitlines()),'SPLIT_CHILD_COUNT '+i)
            no_unresolved(editorial);corrected.append(editorial)
        f=formal['assembly']
        need(f.get('semantic_decision')=='PASS_PRIVATE_VI_TEXT_FIDELITY_WITH_EXACT_EDITS' and f.get('ordered_ids')==g['ids'] and f.get('missing_ids')==[] and f.get('duplicate_ids')==[] and f.get('uncertain_literal_order_identical_to_parent_source') is True and f.get('provider_originals_mutated') is False and f.get('public_release') is False and f.get('audio_certified') is False,'SPLIT_ASSEMBLY_REVIEW')
        need(f.get('uncertain_count')==job['expected_uncertain'] and f.get('recitation_count')==job['expected_recitation'] and f.get('sha256')==SHA(enc(final)) and f.get('bytes')==len(enc(final)) and '\n'.join(corrected)==final,'SPLIT_MERGE_EXACTNESS')
        return self.check_final_alt(g,job,original,final,'ORIGINAL_RESTORED')
    def validate_group(self,g,ev):
        ids=g['ids']; original=join([self.byid[i] for i in ids])
        job=load(self.blob(g['job']))
        need(job.get('task')=='EN_TO_VI' and job.get('talk')==self.talk and job.get('ids')==ids,'WRONG_JOB_TALK_IDS')
        jsrc=job.get('source_text','');need(SHA(enc(jsrc))==job.get('source_sha256'),'JOB_SOURCE_HASH_MISMATCH')
        enb=blocks(jsrc,'EN');need([i for i,_,_ in enb]==ids,'JOB_IDS_MISMATCH')
        need(jsrc.count('[UNCERTAIN')==job.get('expected_uncertain') and jsrc.count('[ORIGINAL RECITATION')==job.get('expected_recitation'),'JOB_MARKER_COUNT')
        no_unresolved(original);no_unresolved(jsrc)
        provenance=ev.get('provenance','PROVIDER_SINGLE_REVIEWED')
        if provenance=='INTERNAL_RECOVERY_REVIEWED':return self.validate_internal(g,ev,job,original)
        if provenance=='EXHAUSTED_STANDARD_SPLIT_MERGED':return self.validate_split(g,ev,job,original)
        need(provenance=='PROVIDER_SINGLE_REVIEWED','UNKNOWN_PROVENANCE')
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
