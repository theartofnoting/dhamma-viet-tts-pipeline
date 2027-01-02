import csv,hashlib,json,pathlib,subprocess,sys,tempfile,unittest
import compile_reviewed_delta as c

def h(s):return hashlib.sha256(s.encode("utf-8")).hexdigest()
class CompilerTest(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.p=pathlib.Path(d.name)
        self.raw="abcdefghi";self.audio=h("audio");self.clip=h("wav")
    def put(self,name,text):
        p=self.p/name;p.write_text(text,encoding="utf-8");return p
    def ref(self,name,o):
        text=json.dumps(o,ensure_ascii=False);self.put(name,text);return {"path":name,"sha256":h(text)}
    def make(self,style="C"):
        raw=self.put("raw.txt",self.raw)
        sh=h(self.raw[:6]);sh2=h(self.raw[6:])
        if style=="C":
            en=f"## C001 `[0, 6)` — `{sh}`\nold phrase. [UNCERTAIN: caution]\n[ORIGINAL RECITATION AUDIO]\n## C002 `[6, 9)` — `{sh2}`\nheld.\n"
            vi=f"## C001 `[0, 6)` — `{sh}`\nold VI. [UNCERTAIN: caution]\n[ORIGINAL RECITATION AUDIO]\n## C002 `[6, 9)` — `{sh2}`\nheld.\n"
            sid="C001";held="C002"
        else:
            en="[P001 EN]\nold phrase. [UNCERTAIN: caution]\n[ORIGINAL RECITATION AUDIO]\n[P001 END]\n[P002 EN]\nheld.\n[P002 END]\n"
            vi="[P001 VI]\nold VI. [UNCERTAIN: caution]\n[ORIGINAL RECITATION AUDIO]\n[P001 END]\n[P002 VI]\nheld.\n[P002 END]\n"
            sid="P001";held="P002"
        self.put("en.txt",en);self.put("vi.txt",vi)
        tiny=self.ref("tiny.json",{"model":"TinyASR","source_sha256":self.audio,"clip_sha256":self.clip,"clip_original_sec":[100,108],"raw_offset":1})
        scribe=self.ref("scribe.json",{"request_status":200,"receipt":{"model_id":"scribe_v3","source_sha256":self.audio,"clip_sha256":self.clip,"start_s":100,"end_s":108}})
        review=self.ref("review.json",{"synthetic":"independent review"})
        spec={"approval":"INDEPENDENT_REVIEWED_EXACT_EDITS_ONLY","owner_scope_ref":"synthetic-owner",
              "reviewer_id":"synthetic-reviewer","review_receipt":review,"talk":"synthetic",
              "raw_sha256":h(self.raw),"raw_offset_unit":"CODEPOINT","source_audio_sha256":self.audio,
              "allowed_spans":[sid],"held_spans":[held],"held_raw_ranges":[[6,9]],
              "lanes":{"EN":{"before_sha256":h(en)},"VI":{"before_sha256":h(vi)}},
              "edits":[{"span":sid,"target_id":"synthetic-RAW1","scope_status":"OWNER_APPROVED_ORDINARY_LECTURE","holds":[],
                        "raw_locator":{"span":[0,6],"span_sha256":sh,"literal_range":[1,3],"literal":"bc"},
                        "evidence":{"mode":"EXACT_SAME_WAV","clip_sec":[100,108],"clip_sha256":self.clip,
                                    "target_locator":"RAW1","tiny":tiny,"scribe":scribe},
                        "EN":{"before":"old phrase","after":"new phrase"},"VI":{"before":"old VI","after":"new VI"}}]}
        return spec,en,vi
    def run_spec(self,s,out="out"):
        self.put("spec.json",json.dumps(s,ensure_ascii=False))
        return c.compile_candidate(self.p/"raw.txt",self.p/"en.txt",self.p/"vi.txt",self.p/"spec.json",self.p/out)
    def test_p_and_c_positive_and_no_overwrite(self):
        for style in ("P","C"):
            spec,en,vi=self.make(style);r=self.run_spec(spec,style)
            self.assertEqual(r["status"],"PRIVATE_STRUCTURAL_CANDIDATE_PENDING_INDEPENDENT_READBACK")
            self.assertEqual((self.p/style/"EN_candidate.txt").read_text(),en.replace("old phrase","new phrase"))
            self.assertEqual((self.p/style/"VI_candidate.txt").read_text(),vi.replace("old VI","new VI"))
            self.assertTrue(all(r[k] is False for k in c.NO_PASS))
            with self.assertRaises(c.Block):self.run_spec(spec,style)
    def test_decorated_id_header_current_layout(self):
        s,en,vi=self.make("C")
        for lane,name,text in (("EN","en.txt",en),("VI","vi.txt",vi)):
            for sid,a,b in (("C001",0,6),("C002",6,9)):
                old=f"## {sid} `[{a}, {b})` — `{h(self.raw[a:b])}`"
                new=f"{sid} — Span [{a}, {b}) ({b-a} codepoints)\nID: {sid} | SPAN: [{a}, {b}) | LEN: {b-a} | CHUNK_SHA256: {h(self.raw[a:b])} | STATUS: DRAFT_TEXT_ONLY"
                text=text.replace(old,new)
            self.put(name,text);s["lanes"][lane]["before_sha256"]=h(text)
        r=self.run_spec(s)
        self.assertEqual(r["status"],"PRIVATE_STRUCTURAL_CANDIDATE_PENDING_INDEPENDENT_READBACK")

    def test_wrong_raw_locator_and_held(self):
        s,_,_=self.make();s["edits"][0]["raw_locator"]["literal"]="wrong"
        with self.assertRaises(c.Block):self.run_spec(s)
        self.assertFalse((self.p/"out").exists())
        s,_,_=self.make();s["held_raw_ranges"]=[[2,4]]
        with self.assertRaises(c.Block):self.run_spec(s)
    def test_wrong_audio_or_clock(self):
        s,_,_=self.make();s["edits"][0]["evidence"]["clip_sec"]=[101,109]
        with self.assertRaises(c.Block):self.run_spec(s)
        s,_,_=self.make();s["source_audio_sha256"]="f"*64
        with self.assertRaises(c.Block):self.run_spec(s)
    def test_wrong_c_header_raw_pin(self):
        s,en,_=self.make();en=en.replace(h(self.raw[:6]),"f"*64,1)
        self.put("en.txt",en);s["lanes"]["EN"]["before_sha256"]=h(en)
        with self.assertRaises(c.Block):self.run_spec(s)
    def test_ambiguous_reverse(self):
        s,en,_=self.make();en=en.replace("old phrase","old phrase new phrase")
        self.put("en.txt",en);s["lanes"]["EN"]["before_sha256"]=h(en)
        with self.assertRaises(c.Block):self.run_spec(s)
    def test_recitation_and_uncertainty_guards(self):
        s,_,_=self.make();s["edits"][0]["EN"]={"before":"[ORIGINAL RECITATION AUDIO]","after":"removed"}
        with self.assertRaises(c.Block):self.run_spec(s)
        s,_,_=self.make();s["edits"][0]["EN"]={"before":"[UNCERTAIN: caution]","after":"certain"}
        with self.assertRaises(c.Block):self.run_spec(s)
    def test_one_lane_missing_and_owner_approval_absent(self):
        s,_,_=self.make();del s["edits"][0]["VI"]
        with self.assertRaises((c.Block,KeyError)):self.run_spec(s)
        s,_,_=self.make();s["approval"]="MACHINE_AGREEMENT"
        with self.assertRaises(c.Block):self.run_spec(s)
    def test_candidate_sha_and_raw_evidence_locator_mismatch(self):
        s,_,_=self.make();s["lanes"]["VI"]["expected_after_sha256"]="f"*64
        with self.assertRaises(c.Block):self.run_spec(s)
        s,_,_=self.make();s["edits"][0]["evidence"]["target_locator"]="RAW2"
        with self.assertRaises(c.Block):self.run_spec(s)
    def test_utf16_multibyte_boundary(self):
        self.assertEqual(c.raw_slice("A😀B",1,3,"UTF16"),"😀")
        with self.assertRaises(c.Block):c.raw_slice("A😀B",1,2,"UTF16")
    def test_cli_actual_entrypoint(self):
        s,_,_=self.make();self.put("spec.json",json.dumps(s))
        p=subprocess.run([sys.executable,str(pathlib.Path(__file__).with_name("compile_reviewed_delta.py")),
            *map(str,[self.p/"raw.txt",self.p/"en.txt",self.p/"vi.txt",self.p/"spec.json",self.p/"output"])],
            capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(json.loads(p.stdout)["status"],"PRIVATE_STRUCTURAL_CANDIDATE_PENDING_INDEPENDENT_READBACK")
if __name__=="__main__":unittest.main()
