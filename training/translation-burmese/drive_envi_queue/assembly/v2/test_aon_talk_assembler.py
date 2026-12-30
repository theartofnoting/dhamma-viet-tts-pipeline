import json, tempfile, unittest, shutil
from pathlib import Path
from aon_talk_assembler import Assembler,descriptor,canon,SHA,enc

class TestAssembly(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.state=self.root/'state';self.backup=self.root/'backup'
        self.en=['[P001 EN]\nOne sentence. [UNCERTAIN: raw အမှန်]\n[P001 END]','[P002 EN]\nTwo sentences. [ORIGINAL RECITATION — KEEP AUDIO]\n[P002 END]']
        self.ids=['P001','P002'];self.ev=[];gs=[]
        self.plan={'schema':1,'talk':'1.999','expected_ids':self.ids,'source_text_only':True,'en_sources':[self.put('en.txt','\n'.join(self.en))],'groups':gs}
        for n,(i,s) in enumerate(zip(self.ids,self.en)):
            masked=s.replace('အမှန်','__AON_MRK_0001__') if n==0 else s
            j=dict(schema=1,task='EN_TO_VI',talk='1.999',ids=[i],source_text=masked,source_sha256=SHA(enc(masked)),original_source_sha256=SHA(enc(s)),expected_uncertain=masked.count('[UNCERTAIN'),expected_recitation=masked.count('[ORIGINAL RECITATION'),marker_map={'__AON_MRK_0001__':'အမှန်'} if n==0 else {})
            jd=self.put('JOB_'+i+'.json',j)
            eq=self.put('en_review_'+i+'.json',dict(decision='EN_TEXT_QA_PRIVATE_PASS',reviewer_role='INDEPENDENT',unresolved=[],talk='1.999',ids=[i],original_source_sha256=SHA(enc(s)),job_source_sha256=j['source_sha256'],job_sha256=jd['sha256']))
            gs.append({'ids':[i],'job':jd,'en_review':eq})
            v=masked.replace(' EN]',' VI]').replace('One sentence.','Một câu.').replace('Two sentences.','Hai câu.')
            r=self.put('result_'+i+'.json',dict(job_name=jd['path'],talk='1.999',ids=[i],source_sha256=j['source_sha256'],status='VI_TEXT_DRAFT_HOLD',finish=['STOP'],text=v))
            q=dict(decision='VI_TEXT_QA_PRIVATE_PASS',reviewer_role='INDEPENDENT',unresolved=[],talk='1.999',ids=[i],job_source_sha256=j['source_sha256'],original_source_sha256=SHA(enc(s)),result_sha256=r['sha256'],reviewed_text_sha256=SHA(enc(v)),provider_finish='STOP',checks={k:True for k in ('semantic_fidelity','privacy_text','speaker_roles_text','chant_markers','source_gaps','complete_output')})
            self.ev.append({'result':r,'vi_review':self.put('vi_review_'+i+'.json',q)})
        self.plan_file=self.root/'plan.json';self.write_plan()
    def tearDown(self):self.tmp.cleanup()
    def put(self,name,d):
        p=self.root/name;p.write_bytes(enc(d) if isinstance(d,str) else canon(d));return descriptor(self.root,p)
    def write_plan(self): self.plan_file.write_bytes(canon(self.plan))
    def asm(self):return Assembler(self.root,self.plan_file,self.state,self.backup)
    def check(self,n):return self.asm().checkpoint(self.ids[n]+'-'+self.ids[n],self.ev[n])
    def mutate_result(self,n,field,value):
        data=json.loads((self.root/self.ev[n]['result']['path']).read_bytes());data[field]=value
        self.ev[n]['result']=self.put('changed_result.json',data)
        q=json.loads((self.root/self.ev[n]['vi_review']['path']).read_bytes());q['result_sha256']=self.ev[n]['result']['sha256'];q['reviewed_text_sha256']=SHA(enc(data['text']))
        self.ev[n]['vi_review']=self.put('changed_review.json',q)
    def test_positive_masked_and_restart(self):
        self.check(0);self.check(1);a=self.asm().assemble()
        self.assertEqual(a['status'],'ASSEMBLED_PRIVATE_TEXT_DRAFT_ONLY')
        v=(self.state/'VI_ASSEMBLED_PRIVATE.txt').read_bytes()
        self.assertIn(enc('အမှန်'),v);self.assertNotIn(b'__AON_MRK',v);self.assertEqual(v.count(b'[P001 VI]'),1)
        self.assertEqual(self.asm().assemble(),a)
        self.assertEqual((self.backup/'VI_ASSEMBLED_PRIVATE.txt').read_bytes(),v)
        self.assertEqual((self.state/'VI_ASSEMBLED_PRIVATE.txt').read_bytes(),v)
    def test_missing_groups_hold(self):
        self.check(0);a=self.asm().assemble()
        self.assertEqual(a['missing_ids'],['P002']);self.assertFalse((self.state/'VI_ASSEMBLED_PRIVATE.txt').exists())
    def test_duplicate_plan(self):
        self.plan['groups'][1]['ids']=['P001'];self.write_plan()
        with self.assertRaisesRegex(ValueError,'INTERVAL'):self.asm()
    def test_out_of_order_plan(self):
        self.plan['groups'].reverse();self.write_plan()
        with self.assertRaisesRegex(ValueError,'INTERVAL'):self.asm()
    def test_marker_loss(self):
        self.mutate_result(0,'text','[P001 VI]\nMột câu.\n[P001 END]')
        with self.assertRaisesRegex(ValueError,'MARKER'):self.check(0)
    def test_wrong_result_hash(self):
        self.mutate_result(0,'source_sha256','0'*64)
        with self.assertRaisesRegex(ValueError,'SOURCE_MISMATCH'):self.check(0)
    def test_wrong_talk(self):
        self.mutate_result(0,'talk','1.998')
        with self.assertRaisesRegex(ValueError,'TALK_IDS'):self.check(0)
    def test_output_hold(self):
        self.mutate_result(0,'status','OUTPUT_HOLD')
        with self.assertRaisesRegex(ValueError,'OUTPUT_HOLD'):self.check(0)
    def test_privacy(self):
        f=self.root/self.ev[0]['vi_review']['path'];q=json.loads(f.read_bytes());q['unresolved']=['privacy'];self.ev[0]['vi_review']=self.put('privacy.json',q)
        with self.assertRaisesRegex(ValueError,'UNRESOLVED_REVIEW'):self.check(0)
    def test_explicit_privacy_marker(self):
        self.mutate_result(0,'text','[P001 VI]\nMột câu. [UNCERTAIN: raw __AON_MRK_0001__] [PRIVACY HOLD]\n[P001 END]')
        with self.assertRaisesRegex(ValueError,'MARKER'):self.check(0)
    def test_wrong_mask_map(self):
        jpath=self.plan['groups'][0]['job']['path'];j=json.loads((self.root/jpath).read_text());j['marker_map']['__AON_MRK_0001__']='wrong'
        self.plan['groups'][0]['job']=self.put(jpath,j)
        epath=self.plan['groups'][0]['en_review']['path'];q=json.loads((self.root/epath).read_text());q['job_sha256']=self.plan['groups'][0]['job']['sha256'];self.plan['groups'][0]['en_review']=self.put(epath,q);self.write_plan()
        with self.assertRaisesRegex(ValueError,'MASK_NOT_REVERSIBLE'):self.check(0)
    def test_truncated(self):
        self.mutate_result(0,'finish',['MAX_TOKENS'])
        with self.assertRaisesRegex(ValueError,'NOT_STOP'):self.check(0)
    def test_changed_plan_refused(self):
        self.check(0);self.plan['comment']='changed';self.write_plan()
        with self.assertRaisesRegex(ValueError,'IMMUTABLE_CONFLICT'):self.asm().assemble()
    def test_restart_backup_only(self):
        self.check(0)
        shutil.rmtree(self.state)
        (self.root/self.ev[0]['result']['path']).unlink() # simulate lost local result, backup exact blob
        a=self.asm().assemble()
        self.assertEqual(a['accepted'][0]['ids'],['P001']);self.assertEqual(a['missing_ids'],['P002'])
        self.check(1);self.assertEqual(self.asm().assemble()['status'],'ASSEMBLED_PRIVATE_TEXT_DRAFT_ONLY')
    def test_extra_checkpoint(self):
        self.check(0);(self.state/'CHECKPOINT_P003-P003_PRIVATE.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'EXTRA_CHECKPOINT'):self.asm().assemble()
    def test_duplicate_output_id(self):
        v=json.loads((self.root/self.ev[0]['result']['path']).read_bytes())['text'];self.mutate_result(0,'text',v+'\n'+v)
        with self.assertRaisesRegex(ValueError,'DUPLICATE_ID'):self.check(0)
    def test_editorial_candidate_exact(self):
        ev=self.ev[0];r=json.loads((self.root/ev['result']['path']).read_bytes());old=r['text'];new=old.replace('Một câu.','Một câu văn.')
        ev['editorial']=self.put('editorial.txt',new)
        q=json.loads((self.root/ev['vi_review']['path']).read_bytes());q['reviewed_text_sha256']=SHA(enc(new));ev['vi_review']=self.put('editorial_qa.json',q)
        self.check(0);self.check(1);a=self.asm().assemble()
        self.assertEqual(a['status'],'ASSEMBLED_PRIVATE_TEXT_DRAFT_ONLY')
        self.assertIn('Một câu văn.',(self.state/'VI_ASSEMBLED_PRIVATE.txt').read_text())
        self.assertEqual(json.loads((self.root/ev['result']['path']).read_bytes())['text'],old)
    def test_hash_mutation_block(self):
        self.check(0);(self.root/self.ev[0]['result']['path']).write_bytes(b'{}')
        a=self.asm().assemble();self.assertTrue(a['blocked_groups']);self.assertFalse((self.state/'VI_ASSEMBLED_PRIVATE.txt').exists())


class TestAlternate(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.state=self.root/'state';self.backup=self.root/'backup'
        self.ids=['P001','P002','P003'];self.en=[f'[{i} EN]\nEnglish {i}. [UNCERTAIN: synthetic {i}]\n[{i} END]' for i in self.ids]
        self.plan={'schema':1,'talk':'1.998','expected_ids':self.ids,'source_text_only':True,'en_sources':[self.put('EN.txt','\n'.join(self.en))],'groups':[]}
        jobs=[]
        for ix in [[0],[1,2]]:
            ids=[self.ids[i] for i in ix];txt='\n'.join(self.en[i] for i in ix);job=dict(schema=1,task='EN_TO_VI',talk='1.998',ids=ids,source_text=txt,source_sha256=SHA(enc(txt)),expected_uncertain=len(ids),expected_recitation=0)
            desc=self.put('JOB_'+ids[0]+'-'+ids[-1]+'.json',job)
            self.plan['groups'].append({'ids':ids,'job':desc});jobs.append(job)
        self.jobs=jobs
        self.plan_file=self.root/'plan.json';self.plan_file.write_bytes(canon(self.plan))
        snapshot={'schema':1,'jobs':[dict(job_name=g['job']['path'],manifest_sha256=g['job']['sha256'],source_sha256=j['source_sha256'],burmese_sha256='a'*64,ids=g['ids'],text_eligible_ids=g['ids'],decision='QA_ELIGIBLE_BUT_PRIOR_PAID_HOLD' if n==0 else 'EN_TEXT_QA_ELIGIBLE_FOR_PRIVATE_VI',audio_certified=False,public_release=False) for n,(g,j) in enumerate(zip(self.plan['groups'],jobs))]}
        self.snapshot=self.put('EN_QA.json',snapshot)
        j=jobs[0];g=self.plan['groups'][0];candidate=self.en[0].replace(' EN]',' VI]').replace('English','Việt')
        d=self.put('internal_candidate.txt',candidate)
        a=self.put('internal_author.json',dict(talk='1.998',ids=g['ids'],source_job_sha256=g['job']['sha256'],source_sha256=j['source_sha256'],VI_text_sha256=d['sha256'],paid_external_calls=0,source_modified=False,existing_paid_artifacts_changed=False))
        corrected=candidate.replace('Việt','Tiếng Việt')
        self.internal={'provenance':'INTERNAL_RECOVERY_REVIEWED','en_review':self.snapshot,'candidate':d,'candidate_receipt':a,'editorial':self.put('internal_editorial.txt',corrected)}
        f=dict(scope='PRIVATE_INDEPENDENT_VI_TEXT_QA_INTERNAL_RECOVERY',decision='PASS_PRIVATE_VI_TEXT_FIDELITY_WITH_DETACHED_EDITS',talk='1.998',ids=g['ids'],source_manifest_sha256=g['job']['sha256'],source_sha256=j['source_sha256'],source_bytes=len(enc(j['source_text'])),recovered_burmese_sha256='a'*64,candidate_sha256=d['sha256'],candidate_bytes=len(enc(candidate)),candidate_prior_receipt_sha256=a['sha256'],audio_certified=False,public_release=False,source_original_mutated=False,marker_checks=dict(uncertain_total=1,uncertain_identical_by_id=True,recitation_lines_identical=True,missing_ids=[],duplicate_ids=[],myanmar_outside_markers=0),paragraphs=[dict(id='P001',lines=1,uncertain=1,recit=0,checks='Synthetic complete independent check')],editorial=dict(sha256=SHA(enc(corrected)),bytes=len(enc(corrected)),replacements=[dict(old='Việt',new='Tiếng Việt',count=1)]))
        self.internal['vi_review']=self.put('formal_internal.json',f)
        gate=self.gate(0,self.internal,corrected);gate.update(candidate_sha256=d['sha256'],candidate_receipt_sha256=a['sha256'],external_paid_calls=0)
        self.internal['clearance']=self.put('gate_internal.json',gate)
        # Two-child synthetic split; first source segment retains LF exactly.
        j=jobs[1];g=self.plan['groups'][1];self.split={'provenance':'EXHAUSTED_STANDARD_SPLIT_MERGED','en_review':self.snapshot,'children':[]};children=[];reconchildren=[];gatechildren=[];corrected=[]
        for n,i in enumerate(g['ids']):
            orig=self.en[n+1];chunk=orig+('\n' if n==0 else '');provider=orig.replace(' EN]',' VI]').replace('English','Việt');ed=provider.replace('Việt','Tiếng Việt');corrected.append(ed);changes=[dict(old='Việt',new='Tiếng Việt',count=1)]
            c={'id':i,'provider_text':self.put(i+'_provider.txt',provider),'editorial':self.put(i+'_editorial.txt',ed),'review':self.put(i+'_review.json',dict(scope='PRIVATE_VI_SEMANTIC_FIDELITY_PASS_EDITORIAL_CORRECTED',source_sha256=SHA(enc(chunk)),provider_text_sha256=SHA(enc(provider)),result_text_sha256=SHA(enc(ed)),changes=changes,uncertainty_unchanged=1,reversal_exact=True))}
            self.split['children'].append(c)
            hashes={k:SHA(enc(i+k)) for k in ['response_sha','draft_sha','settlement_sha']}
            children.append(dict(id=i,source_sha256=SHA(enc(chunk)),source_bytes=len(enc(chunk)),provider_response={'sha256':hashes['response_sha']},provider_draft={'sha256':hashes['draft_sha']},settlement={'sha256':hashes['settlement_sha']},companion=dict(bytes=len(enc(provider)),sha256=SHA(enc(provider))),editorial=dict(bytes=len(enc(ed)),sha256=SHA(enc(ed)),replacements=changes),checks='Synthetic independent all lines',lines=3,uncertain=1,recitation=0))
            reconchildren.append(dict(id=i,**hashes));gatechildren.append(dict(id=i,source_sha256=SHA(enc(chunk)),provider_http=200,finish='STOP',tier='standard',**hashes))
        merged='\n'.join(corrected);self.split['merged']=self.put('merged.txt',merged)
        f=dict(scope='PRIVATE_INDEPENDENT_VI_SEMANTIC_QA_DETACHED_ASSEMBLY',talk='1.998',parent_job=g['job']['path'],parent_manifest_sha256=g['job']['sha256'],parent_source_sha256=j['source_sha256'],recovered_burmese_sha256='a'*64,provider_metadata_provenance='Synthetic HTTP 200, STOP, Standard fixture',children=children,assembly=dict(semantic_decision='PASS_PRIVATE_VI_TEXT_FIDELITY_WITH_EXACT_EDITS',ordered_ids=g['ids'],missing_ids=[],duplicate_ids=[],uncertain_literal_order_identical_to_parent_source=True,provider_originals_mutated=False,public_release=False,audio_certified=False,uncertain_count=2,recitation_count=0,sha256=SHA(enc(merged)),bytes=len(enc(merged))))
        self.split['vi_review']=self.put('formal_split.json',f)
        r={g['job']['path']:dict(mode='EXHAUSTED_STANDARD_CHILDREN',independent_text_qa_pass=True,independent_review_receipt_sha256=self.split['vi_review']['sha256'],state_sha='b'*64,summary_sha='c'*64,children=reconchildren)}
        self.split['reconciliation']=self.put('reconciliation.json',r)
        gate=self.gate(1,self.split,merged);gate.update(reconciliation_sha256=self.split['reconciliation']['sha256'],parent_provider_success=False,parent_exhaustion_confirmed=True,provider_children=gatechildren)
        self.split['clearance']=self.put('gate_split.json',gate)
    def tearDown(self):self.tmp.cleanup()
    def put(self,name,d):
        p=self.root/name;p.write_bytes(enc(d) if isinstance(d,str) else canon(d));return descriptor(self.root,p)
    def gate(self,n,ev,text):
        j=self.jobs[n]
        return dict(decision='VI_TEXT_QA_PRIVATE_PASS',reviewer_role='INDEPENDENT',provenance=ev['provenance'],talk='1.998',ids=j['ids'],job_source_sha256=j['source_sha256'],original_source_sha256=j['source_sha256'],reviewed_text_sha256=SHA(enc(text)),independent_receipt_sha256=ev['vi_review']['sha256'],unresolved=[],audio_certified=False,public_release=False,checks={k:True for k in ('semantic_fidelity','privacy_text','speaker_roles_text','chant_markers','source_gaps','complete_output')})
    def asm(self):return Assembler(self.root,self.plan_file,self.state,self.backup)
    def update_gate(self,ev,change):
        d=json.loads((self.root/ev['clearance']['path']).read_bytes());change(d);ev['clearance']=self.put('mutated_gate.json',d)
    def test_both_provenances_and_backup_restart(self):
        self.asm().checkpoint('P001-P001',self.internal)
        self.assertEqual(self.asm().assemble()['missing_ids'],['P002','P003'])
        self.asm().checkpoint('P002-P003',self.split)
        r=self.asm().assemble();self.assertEqual(r['status'],'ASSEMBLED_PRIVATE_TEXT_DRAFT_ONLY')
        orig=(self.state/'VI_ASSEMBLED_PRIVATE.txt').read_bytes()
        shutil.rmtree(self.state);(self.root/self.internal['candidate']['path']).unlink();(self.root/self.split['children'][0]['provider_text']['path']).unlink()
        self.assertEqual(self.asm().assemble(),r)
        self.assertEqual((self.state/'VI_ASSEMBLED_PRIVATE.txt').read_bytes(),orig)
        self.assertEqual(orig.count(b'[P001 VI]'),1)
    def test_internal_fake_provider_stop(self):
        self.update_gate(self.internal,lambda d:d.update(provider_finish='STOP'))
        with self.assertRaisesRegex(ValueError,'NOT_PROVIDER'):self.asm().checkpoint('P001-P001',self.internal)
    def test_internal_source_or_receipt_mutation(self):
        self.update_gate(self.internal,lambda d:d.update(job_source_sha256='0'*64))
        with self.assertRaisesRegex(ValueError,'HASH_OR_SCOPE'):self.asm().checkpoint('P001-P001',self.internal)
    def test_split_missing_child(self):
        self.split['children'].pop()
        with self.assertRaisesRegex(ValueError,'CHILD_IDS_ORDER'):self.asm().checkpoint('P002-P003',self.split)
    def test_split_duplicate_child(self):
        self.split['children'][1]=self.split['children'][0]
        with self.assertRaisesRegex(ValueError,'CHILD_IDS_ORDER'):self.asm().checkpoint('P002-P003',self.split)
    def test_split_non_stop(self):
        self.update_gate(self.split,lambda d:d['provider_children'][1].update(finish='MAX_TOKENS'))
        with self.assertRaisesRegex(ValueError,'CHILD_NOT_STOP'):self.asm().checkpoint('P002-P003',self.split)
    def test_split_parent_success_faked(self):
        self.update_gate(self.split,lambda d:d.update(parent_provider_success=True))
        with self.assertRaisesRegex(ValueError,'PARENT_OR_CHILD_SCOPE'):self.asm().checkpoint('P002-P003',self.split)
    def test_split_wrong_child_provider_response_sha(self):
        self.update_gate(self.split,lambda d:d['provider_children'][1].update(response_sha='0'*64))
        with self.assertRaisesRegex(ValueError,'PROVIDER_HASH'):self.asm().checkpoint('P002-P003',self.split)
    def test_split_wrong_merged_text(self):
        orig=(self.root/self.split['merged']['path']).read_text();bad=orig.replace('Tiếng Việt','Bad',1);self.split['merged']=self.put('bad_merged.txt',bad)
        self.update_gate(self.split,lambda d:d.update(reviewed_text_sha256=SHA(enc(bad))))
        with self.assertRaisesRegex(ValueError,'MERGE_EXACTNESS'):self.asm().checkpoint('P002-P003',self.split)
    def test_alt_unresolved_privacy(self):
        self.update_gate(self.internal,lambda d:d['checks'].update(privacy_text=False))
        with self.assertRaisesRegex(ValueError,'UNRESOLVED_REVIEW'):self.asm().checkpoint('P001-P001',self.internal)

if __name__=='__main__':unittest.main()
