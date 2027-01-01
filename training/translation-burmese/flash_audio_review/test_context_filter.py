import hashlib, tempfile, unittest
from pathlib import Path
from context_filter import classify, parse_draft, filter_rows, REVIEW
class FilterTest(unittest.TestCase):
    def test_uncertain(self):
        text="UNCERTAIN: စာသား တရား, then speaks စာ."
        i=text.index("စာသား");self.assertEqual(classify(text,i,i+len("စာသား")),"EXPLICIT_UNCERTAIN_UNBRACKETED")
        i=text.rindex("စာ");self.assertEqual(classify(text,i,i+len("စာ")),REVIEW)
    def test_spelled(self):
        text="Word [spelled စာသား] but စာ."
        i=text.index("စာသား");self.assertEqual(classify(text,i,i+len("စာသား")),"EXPLICIT_SPELLED_SOURCE")
        i=text.rindex("စာ");self.assertEqual(classify(text,i,i+len("စာ")),REVIEW)
    def test_quote(self):
        text='“စာသား” [UNCERTAIN: pronunciation uncertain]; စာ'
        i=text.index("စာသား");self.assertEqual(classify(text,i,i+len("စာသား")),"QUOTED_SOURCE_WITH_NOTE")
        i=text.rindex("စာ");self.assertEqual(classify(text,i,i+len("စာ")),REVIEW)
    def test_exact_offsets_and_sha(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);raw=b"[P001 EN]\nword\n[P001 END]\n";(d/"9.999_Dhamma_Talk_eng.txt").write_bytes(raw)
            t=parse_draft(raw,"EN")["P001"];r={"talk":"9.999","span":"P001","lang":"EN","rule":"BURMESE_OUTSIDE_EXPLICIT_MARKER","offset_start_in_span":"0","offset_end_in_span":"4","before":"word","EN_sha256":hashlib.sha256(raw).hexdigest()}
            self.assertEqual(filter_rows([r],d)[0]["secondary_screen"],REVIEW)
            with self.assertRaises(ValueError):filter_rows([dict(r,EN_sha256="0"*64)],d)
            with self.assertRaises(ValueError):filter_rows([dict(r,before="bad")],d)
    def test_legacy(self):
        s=b"intro\n\\[P001\\]\nword\n\\[P002\\]\nnext\n"
        self.assertEqual(list(parse_draft(s,"VI")),["P001","P002"])
        with self.assertRaises(ValueError):parse_draft(b"[P001 EN]\nword\n[P001 END]\n[P002 EN]\nmissing","EN")
    def test_exact_original_ids_and_offsets(self):
        ids=["P001","C001","CNEW001","CTAIL001"]
        raw="".join(f"[{sid} EN]\r\nword စာ\r\n[{sid} END]\r\n" for sid in ids).encode()
        self.assertEqual(list(parse_draft(raw,"EN")),ids)
        self.assertEqual(parse_draft(raw,"EN")["CNEW001"],"word စာ\r\n")
        legacy="".join(f"\\[{sid}\\]\nword\n" for sid in ids).encode()
        self.assertEqual(list(parse_draft(legacy,"VI")),ids)
        with tempfile.TemporaryDirectory() as d:
            d=Path(d)
            (d/"9.999_Dhamma_Talk_eng.txt").write_bytes(raw)
            r={"talk":"9.999","lang":"EN","rule":"BURMESE_OUTSIDE_EXPLICIT_MARKER",
               "offset_start_in_span":"5","offset_end_in_span":"8","before":"စာ",
               "EN_sha256":hashlib.sha256(raw).hexdigest()}
            # Use Python string offsets (not byte offsets); body is unchanged.
            r["offset_end_in_span"]=str(5+len("စာ"))
            for sid in ids:
                row=dict(r,span=sid)
                self.assertEqual(filter_rows([row],d)[0]["span"],sid)
                self.assertEqual(filter_rows([row],d)[0]["secondary_screen"],REVIEW)
            with self.assertRaises(ValueError):filter_rows([dict(r,span="C002")],d)
            with self.assertRaises(ValueError):filter_rows([dict(r,span="CNEW001",before="bad")],d)
            with self.assertRaises(ValueError):filter_rows([dict(r,span="CNEW001",EN_sha256="0"*64)],d)

    def test_no_hidden_or_unassigned_markers(self):
        p=b"[P001 EN]\nword\n[P001 END]\n"
        cases=[
            p+b"[C001 EN]\nmissing end",
            p+b"[C001 EN]\nword\n[C002 END]\n",
            p+b"[CNEW001 VI]\nword\n[CNEW001 END]\n",
            p+p,
            p+b"\\[C001\\]\nlegacy words",
            p+b"[CX001 EN]\nword\n[CX001 END]\n",
            b"[P001 EN]\nword\n## C001 [0,2)\nmore text\n[P001 END]\n",
            b"[P001 EN]\nword\n**CNEW001**\nmore text\n[P001 END]\n",
            b"[P001 EN]\nword\n[C001 EN]\nword\n[C001 END]\n[P001 END]\n",
            p+b"unassigned speech",
            p+b"[C001 EN\nword\n[C001 END]\n",
            p+b"[C001 EN]\n \n[C001 END]\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):parse_draft(raw,"EN")

if __name__=="__main__":unittest.main()
