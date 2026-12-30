"""Synthetic enqueue tests: no API, no real user data."""
import tempfile,unittest
from pathlib import Path
from aon_envi_drive_worker import sha,read,write,original_source,MYANMAR_RUN
from aon_envi_enqueue import build,glossary_map
class TestEnqueue(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.src=self.root/"sources";self.src.mkdir();self.q=self.root/"private_queue"
        for p in ("queue","state","results"):(self.q/p).mkdir(parents=True)
        self.g={"Dhamma":"Pháp","sati":"niệm","unrelated":"không dùng"}
    def tearDown(self):self.tmp.cleanup()
    def create(self,ids=("P001","P002","P003","P004"),privacy=(),completed=(),bare=False):
        arr=[]
        for i in ids:
            start=f"{i} EN" if bare else f"[{i} EN]"
            end=f"{i} END" if bare else f"[{i} END]"
            label="UNCERTAIN: neutral" if bare else "[UNCERTAIN: neutral]"
            if i in privacy:label=("PRIVACY: private neutral" if bare else "[PRIVACY: private neutral]")
            arr.append(start+"\nDhamma and sati. "+label+"\n"+end)
        s="\n\n".join(arr)+"\n";p=self.src/"reviewed_en.txt";p.write_bytes(s.encode())
        return {"schema":1,"task":"EN_TO_VI","talk":"1.001","reviewed_for_queue":True,
            "sources":[{"path":p.name,"sha256":sha(p.read_bytes()),"marker_style":"BARE_PROVIDER" if bare else "BRACKET"}],
            "eligible_ids":[i for i in ids if i not in privacy and i not in completed],"excluded_privacy_ids":list(privacy),"already_completed_vi_ids":list(completed)}
    def run_build(self,m,commit=True,n=3):
        return build(m,self.src,self.q,self.g,group_size=n,commit=commit)
    def test_dry_run_then_commit_and_skip_duplicate(self):
        m=self.create();r=self.run_build(m,False)
        self.assertEqual(r["planned"],2);self.assertEqual(r["staged"],0);self.assertEqual(list((self.q/"queue").glob("*.json")),[])
        r=self.run_build(m);self.assertEqual(r["staged"],2)
        jobs=[read(p) for p in (self.q/"queue").glob("*.json")]
        self.assertEqual({k for j in jobs for k in j["glossary_vi"]},{"Dhamma","sati"})
        self.assertTrue(all(j["source_sha256"]==sha(j["source_text"].encode()) for j in jobs))
        again=self.run_build(m);self.assertEqual(again["staged"],0);self.assertEqual(len(again["skipped_existing_ids"]),4)
    def test_partial_overlap_new_ids_only(self):
        m=self.create(("P001","P002"));self.run_build(m)
        m=self.create();r=self.run_build(m);self.assertEqual(r["skipped_existing_ids"],["P001","P002"])
        self.assertEqual([j["ids"] for j in r["jobs"]],[["P003","P004"]])
    def test_changed_existing_block_rejected(self):
        m=self.create(("P001","P002"));self.run_build(m)
        m=self.create();p=self.src/"reviewed_en.txt";p.write_bytes(p.read_bytes().replace(b"Dhamma and sati.",b"Changed English.",1))
        m["sources"][0]["sha256"]=sha(p.read_bytes())
        with self.assertRaises(ValueError):self.run_build(m)
        self.assertEqual(len(list((self.q/"queue").glob("*.json"))),1)
    def test_exclusions_do_not_cross_gaps(self):
        m=self.create(("P001","P002","P003","P004","P005"),privacy=("P002",),completed=("P004",))
        r=self.run_build(m,n=4)
        self.assertEqual([j["ids"] for j in r["jobs"]],[["P001"],["P003"],["P005"]])
        for p in (self.q/"queue").glob("*.json"):self.assertNotIn("PRIVACY:",read(p)["source_text"])
    def test_bare_provider_style(self):
        m=self.create(bare=True);r=self.run_build(m)
        self.assertEqual(r["staged"],2)
        self.assertTrue(all(read(p)["marker_style"]=="BARE_PROVIDER" for p in (self.q/"queue").glob("*.json")))
    def test_tampered_export(self):
        m=self.create();p=self.src/"reviewed_en.txt";p.write_bytes(p.read_bytes()+b"changed")
        with self.assertRaises(ValueError):self.run_build(m)
        self.assertEqual(list((self.q/"queue").glob("*.json")),[])
    def test_explicit_review_required_and_all_ids_classified(self):
        m=self.create();m["reviewed_for_queue"]=False
        with self.assertRaises(ValueError):self.run_build(m)
        m["reviewed_for_queue"]=True;m["eligible_ids"].remove("P002")
        with self.assertRaises(ValueError):self.run_build(m)
        self.assertEqual(list((self.q/"queue").glob("*.json")),[])
    def test_history_only_overlap_stops(self):
        m=self.create();n="JOB_1.001_P001-P001_123456789abc.json";write(self.q/"state"/n,{"job_name":n,"talk":"1.001","ids":["P001"],"status":"RESERVED_SUBMITTING","amount_vnd":"0"})
        with self.assertRaises(ValueError):self.run_build(m)
        self.assertEqual(list((self.q/"queue").glob("*.json")),[])
    def test_privacy_marker_in_eligible_rejected_all_before_write(self):
        m=self.create(privacy=("P004",));m["excluded_privacy_ids"]=[];m["eligible_ids"].append("P004")
        with self.assertRaises(ValueError):self.run_build(m)
        self.assertEqual(list((self.q/"queue").glob("*.json")),[])
    def test_inline_bare_privacy_marker_rejected(self):
        m=self.create(privacy=("P004",),bare=True);m["excluded_privacy_ids"]=[];m["eligible_ids"].append("P004")
        with self.assertRaises(ValueError):self.run_build(m)
        self.assertEqual(list((self.q/"queue").glob("*.json")),[])
    def test_canonical_pali_target_term_headers(self):
        p=self.root/"synthetic_pali_to_vietnamese.csv"
        p.write_text("pali,target_term\nsati,niệm\n",encoding="utf-8")
        self.assertEqual(glossary_map(p),{"sati":"niệm"})
    def test_enqueue_reversible_masked_marker_source_and_duplicate(self):
        m=self.create(("P001","P002"));p=self.src/"reviewed_en.txt";raw=p.read_text().replace("[UNCERTAIN: neutral]","[UNCERTAIN: မြန်မာ neutral]",1)
        p.write_bytes(raw.encode());m["sources"][0]["sha256"]=sha(p.read_bytes())
        r=self.run_build(m);self.assertEqual(r["staged"],1)
        j=read(next((self.q/"queue").glob("*.json")));self.assertIsNone(MYANMAR_RUN.search(j["source_text"]))
        self.assertIn("မြန်မာ",original_source(j));self.assertEqual(sha(original_source(j).encode()),j["original_source_sha256"])
        self.assertEqual(self.run_build(m)["staged"],0)
    def test_enqueue_unmasked_myanmar_outside_marker(self):
        m=self.create();p=self.src/"reviewed_en.txt";p.write_bytes(p.read_bytes().replace(b"Dhamma and sati.","မြန်မာ".encode(),1));m["sources"][0]["sha256"]=sha(p.read_bytes())
        with self.assertRaises(ValueError):self.run_build(m)
        self.assertEqual(list((self.q/"queue").glob("*.json")),[])
if __name__=="__main__":unittest.main(verbosity=2)
