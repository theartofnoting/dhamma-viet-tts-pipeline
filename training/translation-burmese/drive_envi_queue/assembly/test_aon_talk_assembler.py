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

if __name__=='__main__':unittest.main()
