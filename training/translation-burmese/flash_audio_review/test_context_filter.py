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
if __name__=="__main__":unittest.main()
