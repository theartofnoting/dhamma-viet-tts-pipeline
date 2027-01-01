import copy,csv,json,tempfile,unittest
from pathlib import Path
from aon_workflow import audit,verify_release,digest,CHECKS,ARTIFACTS,check_ledger
class TestWorkflow(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
  self.m={"talk_id":"1.001","folder_transfer":False,"artifacts":{}}
  for a in ARTIFACTS:
   p=self.root/a;p.write_text(a);self.m["artifacts"][a]={"path":a,"sha256":digest(p)}
  self.r={"talk_id":"1.001","author":"translator","reviewer":"reviewer","reviewer_kind":"HUMAN","owner_approval":{"decision":"APPROVED","reference":"signed receipt","approved_by":"owner"},"source_sha256":{k:v["sha256"] for k,v in self.m["artifacts"].items()},"checks":{k:{"status":"PASS","evidence":"reference"} for k in CHECKS},"issues_open":0}
 def tearDown(self):self.temp.cleanup()
 def gate(self):return verify_release(self.m,self.r,self.root)["status"]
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
