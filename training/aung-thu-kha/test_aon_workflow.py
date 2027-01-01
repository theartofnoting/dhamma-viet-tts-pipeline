import contextlib,copy,csv,io,json,sys,tempfile,unittest
from unittest import mock
from pathlib import Path
from aon_workflow import audit,verify_release,digest,main,CHECKS,ARTIFACTS,check_ledger
class TestWorkflow(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
  self.m={"talk_id":"1.001","folder_transfer":False,"artifacts":{}}
  for a in ARTIFACTS:
   p=self.root/a;p.write_text(a);self.m["artifacts"][a]={"path":a,"sha256":digest(p)}
  pins={k:v["sha256"] for k,v in self.m["artifacts"].items()}
  self.doc={"talk_id":"1.001","covers":list(CHECKS)+["owner_approval"],"source_sha256":pins}
  ref=self.evidence("evidence.json",self.doc)
  self.r={"talk_id":"1.001","author":"translator","reviewer":"reviewer","reviewer_kind":"HUMAN","owner_approval":{"decision":"APPROVED","reference":dict(ref),"approved_by":"owner"},"source_sha256":dict(pins),"checks":{k:{"status":"PASS","evidence":dict(ref)} for k in CHECKS},"issues_open":0}
 def evidence(self,name,content):
  p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True)
  p.write_text(content if isinstance(content,str) else json.dumps(content),encoding="utf8")
  return {"path":name,"sha256":digest(p)}
 def held(self,expected):
  r=verify_release(self.m,self.r,self.root);self.assertEqual(r["status"],"HOLD")
  self.assertTrue(any(expected in e for e in r["errors"]),r["errors"])
 def use(self,ref):self.r["checks"]["pali"]["evidence"]=ref
 def tearDown(self):self.temp.cleanup()
 def gate(self):return verify_release(self.m,self.r,self.root)["status"]
 def test_text_reference_is_not_evidence(self):
  self.use("reference");self.held("pali")
 def test_text_owner_reference_is_not_evidence(self):
  self.r["owner_approval"]["reference"]="signed receipt";self.held("owner_approval")
 def test_evidence_path_escapes(self):
  with tempfile.TemporaryDirectory() as other:
   outside=Path(other)/"e.json";outside.write_text(json.dumps(self.doc));pin=digest(outside)
   (self.root/"link.json").symlink_to(outside)
   (self.root/"linkdir").symlink_to(other,target_is_directory=True)
   inside=self.r["checks"]["pali"]["evidence"]
   for path in (str(outside),"link.json","linkdir/e.json",f"../{Path(other).name}/e.json",str(self.root/"evidence.json"),"sub/../evidence.json","","a\0b",None,5):
    with self.subTest(path=path):
     self.use({"path":path,"sha256":pin if path!="sub/../evidence.json" else inside["sha256"]});self.held("pali")
 def test_evidence_missing_empty_or_drifted(self):
  self.use({"path":"nope.json","sha256":"0"*64});self.held("pali")
  self.use(self.evidence("empty.json",""));self.held("empty")
  ref=self.evidence("drift.json",self.doc);(self.root/"drift.json").write_text(json.dumps(self.doc)+" ");self.use(ref);self.held("does not match")
  self.use({"path":"evidence.json"});self.held("sha256")
  self.use({"path":"evidence.json","sha256":5});self.held("sha256")
 def test_owner_approval_must_be_covered(self):
  self.r["owner_approval"]["reference"]=self.evidence("o.json",{**self.doc,"covers":list(CHECKS)});self.held("owner_approval")
 def test_symlink_loop(self):
  (self.root/"loop").symlink_to("loop");self.use({"path":"loop","sha256":"0"*64});self.held("pali")
 def test_evidence_content(self):
  pins=self.doc["source_sha256"]
  cases=["not json","[]","null",'"x"',"{}",{**self.doc,"talk_id":"1.002"},{**self.doc,"covers":["mapping"]},{**self.doc,"covers":"pali"},{**self.doc,"source_sha256":{**pins,"vi":"0"*64}},{**self.doc,"source_sha256":{k:v for k,v in pins.items() if k!="vi"}},{**self.doc,"source_sha256":None}]
  for i,content in enumerate(cases):
   with self.subTest(content=content):
    self.use(self.evidence(f"case{i}.json",content));self.held("pali")
 def test_old_version_evidence(self):
  (self.root/"vi").write_text("new version");pin=digest(self.root/"vi")
  self.m["artifacts"]["vi"]["sha256"]=pin;self.r["source_sha256"]["vi"]=pin;self.held("not bound to the current source")
 def test_one_file_per_item(self):
  self.use(self.evidence("pali.json",{**self.doc,"covers":["pali"]}));self.assertEqual(self.gate(),"ELIGIBLE_FOR_MANUAL_RELEASE")
 def test_wrong_types_hold_without_crashing(self):
  good_m,good_r=copy.deepcopy(self.m),copy.deepcopy(self.r)
  for value in (None,[],"x",5,True,{}):
   for key in ("talk_id","artifacts","folder_transfer"):
    with self.subTest(manifest=key,value=value):
     self.m,self.r={**good_m,key:value},good_r
     if not (key=="folder_transfer" and value is True):
      self.assertEqual(self.gate(),"HOLD")
   for key in ("talk_id","author","reviewer","owner_approval","source_sha256","checks","issues_open"):
    with self.subTest(receipt=key,value=value):
     self.m,self.r=good_m,{**good_r,key:value}
     if not (key in ("author","reviewer") and value=="x"):self.assertEqual(self.gate(),"HOLD")
   with self.subTest(document=value):
    self.assertEqual(verify_release(value,good_r,self.root)["status"],"HOLD")
    self.assertEqual(verify_release(good_m,value,self.root)["status"],"HOLD")
  for value in (False,0.0,"0"):
   self.m,self.r=good_m,{**good_r,"issues_open":value};self.held("open issues")
  self.m,self.r={**good_m,"folder_transfer":1},good_r;self.held("folder_transfer")
 def cli(self,release="out/release.json"):
  (self.root/"manifest.json").write_text(json.dumps(self.m));(self.root/"receipt.json").write_text(json.dumps(self.r))
  argv=["x","--out",str(self.root/"out/gate.json"),"gate",str(self.root/"manifest.json"),str(self.root/"receipt.json")]
  if release:argv+=["--release-manifest",str(self.root/release)]
  with mock.patch.object(sys,"argv",argv),contextlib.redirect_stdout(io.StringIO()):code=main()
  return code,json.loads((self.root/"out/gate.json").read_text())
 def test_release_manifest_lists_exact_files_only(self):
  code,_=self.cli();self.assertEqual(code,0)
  raw=(self.root/"out/release.json").read_text();doc=json.loads(raw)
  self.assertEqual(set(doc),{"kind","schema_version","talk_id","files","receipt_sha256"})
  self.assertEqual(doc["talk_id"],"1.001");self.assertEqual(doc["receipt_sha256"],digest(self.root/"receipt.json"))
  self.assertEqual(doc["files"],{a:{"name":a,"sha256":digest(self.root/a)} for a in ARTIFACTS})
  for private in ("translator","reviewer","owner",str(self.root),"evidence"):self.assertNotIn(private,raw)
 def test_hold_removes_old_release_manifest(self):
  self.cli();self.assertTrue((self.root/"out/release.json").is_file())
  self.r["issues_open"]=1;code,result=self.cli()
  self.assertEqual((code,result["status"]),(2,"HOLD"));self.assertFalse((self.root/"out/release.json").exists())
 def test_unreadable_input_holds_and_removes_old_release(self):
  self.cli();(self.root/"receipt.json").write_text("{broken")
  argv=["x","--out",str(self.root/"out/gate.json"),"gate",str(self.root/"manifest.json"),str(self.root/"receipt.json"),"--release-manifest",str(self.root/"out/release.json")]
  with mock.patch.object(sys,"argv",argv),contextlib.redirect_stdout(io.StringIO()):self.assertEqual(main(),2)
  self.assertFalse((self.root/"out/release.json").exists())
 def test_release_path_never_destroys_other_files(self):
  for target in ("vi","manifest.json","receipt.json","evidence.json","out/gate.json"):
   with self.subTest(target=target):
    code,result=self.cli(target);self.assertEqual((code,result["status"]),(2,"HOLD"))
    if target!="out/gate.json":self.assertTrue((self.root/target).is_file());self.assertNotIn("aon_release_manifest",(self.root/target).read_text())
 def test_unsafe_file_name_blocks_release(self):
  (self.root/"a@b.txt").write_text("vi");self.m["artifacts"]["vi"]={"path":"a@b.txt","sha256":digest(self.root/"vi")}
  code,result=self.cli();self.assertEqual(code,2);self.assertIn("not safe",result["errors"][0]);self.assertFalse((self.root/"out/release.json").exists())
 def test_no_release_option_writes_none(self):
  self.assertEqual(self.cli(None)[0],0);self.assertFalse((self.root/"out/release.json").exists())
 def rebind(self,role,item):
  # Receipt and evidence agree with the manifest, so only the duplicate can cause the HOLD.
  self.m["artifacts"][role]=item;pins={k:v["sha256"] for k,v in self.m["artifacts"].items()}
  ref=self.evidence("evidence.json",{**self.doc,"source_sha256":pins});self.r["source_sha256"]=pins
  self.r["owner_approval"]["reference"]=ref
  for record in self.r["checks"].values():record["evidence"]=ref
 def test_same_path_for_two_artifacts(self):
  self.rebind("vi",dict(self.m["artifacts"]["en"]))
  self.assertEqual(verify_release(self.m,self.r,self.root)["errors"],["identical artifacts: en and vi"])
 def test_same_content_under_two_names(self):
  (self.root/"copy").write_text("raw")
  self.rebind("timeline",{"path":"copy","sha256":digest(self.root/"copy")})
  self.assertEqual(verify_release(self.m,self.r,self.root)["errors"],["identical artifacts: raw and timeline"])
 def test_valid_receipts(self):self.assertEqual(self.gate(),"ELIGIBLE_FOR_MANUAL_RELEASE")
 def test_changed_audio(self):
  (self.root/"audio").write_text("different");self.assertEqual(self.gate(),"HOLD")
 def test_missing_audio(self):
  (self.root/"audio").unlink();self.assertEqual(self.gate(),"HOLD")
 def test_review_is_ai(self):
  self.r["reviewer_kind"]="MODEL";self.assertEqual(self.gate(),"HOLD")
 def test_self_review(self):
  self.r["reviewer"]=self.r["author"];self.assertEqual(self.gate(),"HOLD")
 def test_unknown_recitation(self):
  self.r["checks"]["recitation"]["status"]="UNKNOWN";self.assertEqual(self.gate(),"HOLD")
 def test_missing_timeline(self):
  del self.m["artifacts"]["timeline"];self.assertEqual(self.gate(),"HOLD")
 def test_missing_approval(self):
  del self.r["owner_approval"];self.assertEqual(self.gate(),"HOLD")
 def test_folder_transfer(self):
  self.m["folder_transfer"]=True;self.assertEqual(self.gate(),"HOLD")
  self.m["adr026_start_middle_end"]=["MATCH","MATCH","MATCH"];self.assertEqual(self.gate(),"ELIGIBLE_FOR_MANUAL_RELEASE")
 def test_wrong_id(self):
  self.r["talk_id"]="1.002";self.assertEqual(self.gate(),"HOLD")
 def test_open_issue(self):
  self.r["issues_open"]=1;self.assertEqual(self.gate(),"HOLD")
 def p(self,lang,body):
  mark={"eng":"EN","viet":"VI"}[lang]
  (self.root/f"1.001_Dhamma_Talk_{lang}.txt").write_text(f"[P001 {mark}]\n{body}\n[P001 END]\n")
 def test_draft_not_release(self):
  self.p("eng","text");self.p("viet","text");r=audit(self.root);self.assertEqual(r["structural_ok"],1);self.assertEqual(r["release_certified"],0)
 def test_ordinary_uncertain_is_not_marker(self):
  self.p("eng","uncertain text [UNCERTAIN: source]");self.p("viet","chưa rõ [UNCERTAIN: source]");self.assertEqual(audit(self.root)["structural_ok"],1)
 def test_missing_uncertainty(self):
  self.p("eng","text [UNCERTAIN: source]");self.p("viet","text");self.assertEqual(audit(self.root)["structural_hold"],1)
 def test_missing_marker(self):
  self.p("eng","text [ORIGINAL RECITATION]");self.p("viet","text");self.assertEqual(audit(self.root)["structural_hold"],1)
 def test_missing_pair(self):
  self.p("eng","text");self.assertEqual(audit(self.root)["structural_hold"],1)
 def test_mixed_native_and_bracketed(self):
  for lang in ("eng","viet"):
   mark={"eng":"EN","viet":"VI"}[lang]
   (self.root/f"1.001_Dhamma_Talk_{lang}.txt").write_text(f"P001 {mark}\nUNCERTAIN: source\nP001 END\n[P002 {mark}]\ntext\n[P002 END]\n")
  r=audit(self.root);self.assertEqual(r["structural_ok"],1);self.assertEqual(r["rows"][0]["counts"]["en_spans"],2)
 def test_missing_span(self):
  self.p("eng","text");self.p("viet","text");p=self.root/"1.001_Dhamma_Talk_viet.txt";p.write_text(p.read_text().replace("P001","P002"));self.assertEqual(audit(self.root)["structural_hold"],1)
 def test_legacy_anchor(self):
  for lang in ("eng","viet"):
   (self.root/f"1.001_Dhamma_Talk_{lang}.txt").write_text(r"\[P001\]"+"\ntext\n")
  self.assertEqual(audit(self.root)["structural_ok"],1)
 def test_unknown_plan(self):
  p=self.root/"ledger.csv";p.write_text("Mã bài,Bản dịch Anh–Việt,Đoạn đã rà văn bản,Tổng đoạn (kế hoạch)\n1.001,Chưa xác minh,0,Chưa rõ\n",encoding="utf8")
  self.assertEqual(check_ledger(p)["unknown_planned"],1);self.assertFalse(check_ledger(p)["errors"])
 def test_duplicate_ledger(self):
  p=self.root/"ledger.csv";p.write_text("Mã bài,Đoạn đã rà văn bản,Tổng đoạn (kế hoạch)\n1.001,1,2\n1.001,1,2\n",encoding="utf8");self.assertTrue(check_ledger(p)["errors"])
if __name__=="__main__":unittest.main()
