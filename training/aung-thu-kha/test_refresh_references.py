"""Meaning-only Pāli references must remain separate from pronunciation and audio."""
import csv,json,tempfile,unittest
from pathlib import Path
from refresh_references import translation_references,produce,git_sha

def row(pali, en="Meaning", vi="Nghĩa"):
    return {"pali":pali,"englishTerm":en,"vietnameseTerm":vi,
            "source":"https://example.org/reference","note":"Text only; no audio claim"}

def block(rows):
    return "export const PALI_TRANSLATION_REFERENCES = "+json.dumps(rows,ensure_ascii=False)+" as const;"

class ReferenceTests(unittest.TestCase):
    def test_short_and_full_separate(self):
        r=[row("short","Knowledge","Tri kiến"),row("short-visuddhi","Purification","Thanh tịnh")]
        self.assertEqual(translation_references(block(r)),r)
    def test_missing_canonical_reference_fails(self):
        with self.assertRaises(ValueError):
            translation_references("export const PALI_GLOSSARY = [];")
    def test_duplicate_and_bad_fields_fail(self):
        for r in ([row("Test"),row("test")],[row("term",en="bad\tfield")],[dict(row("term"),source="private")]):
            with self.subTest(r=r),self.assertRaises(ValueError):
                translation_references(block(r))
    def make_source(self,root,entries):
        training=root/"training";training.mkdir()
        data=root/"src"/"data";data.mkdir(parents=True)
        (training/"burmese_corrections.jsonl").write_text(json.dumps({"before":"a","after":"b"})+"\n",encoding="utf8")
        ts="export const PALI_GLOSSARY: PaliTerm[] = [\n  pali: \"base\", burmese: \"base\", englishTerm: \"Base\", vietnameseTerm: \"Gốc\"\n];\n"
        (data/"paliGlossary.ts").write_text(ts+block(entries),encoding="utf8")
        (data/"paliExtracted.json").write_text(json.dumps([{"pali":"other","englishTerm":"Other","vietnameseTerm":"Khác"}]),encoding="utf8")
    def test_exact_three_views_and_provenance(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); out=root/"out"
            self.make_source(root,[row("short"),row("short-visuddhi")])
            stats=produce(root,out)
            self.assertEqual(set(stats),{"burmese_common_errors.tsv","pali_to_en.tsv","pali_to_vi.tsv"})
            self.assertEqual(stats["pali_to_en.tsv"],4)
            for lang in ("en","vi"):
                with (out/("pali_to_"+lang+".tsv")).open(encoding="utf8") as f:
                    entries=list(csv.DictReader(f,delimiter="\t"))
                short=next(x for x in entries if x["pali"]=="short")
                full=next(x for x in entries if x["pali"]=="short-visuddhi")
                self.assertEqual(short["status"],"VERIFIED_TEXT_REFERENCE_NOT_AUDIO")
                self.assertEqual(full["status"],short["status"])
                self.assertIn(git_sha(root/"src"/"data"/"paliGlossary.ts"),short["source"])
                self.assertIn("https://example.org/reference",short["source"])
                self.assertEqual(next(x for x in entries if x["pali"]=="other")["status"],"EXTRACTED_UNVERIFIED_REFERENCE")
            self.assertEqual(set(p.name for p in out.iterdir()),set(stats))
    def test_collision_with_existing_glossary_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.make_source(root,[row("base")])
            with self.assertRaisesRegex(ValueError,"duplicate translation-only"):
                produce(root,root/"out")
if __name__=="__main__":unittest.main()
