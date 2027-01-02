import csv,hashlib,sys,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
from text_screen import main,read_pair,screen

class ScreenTest(unittest.TestCase):
    def test_pinned_pair_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            en="[P001 EN]\nA term [spelled စာသား].\n[P001 END]\n".encode()
            vi="[P001 VI]\nMột từ [spelled စာသား].\n[P001 END]\n".encode()
            (p/"9.999_Dhamma_Talk_eng.txt").write_bytes(en)
            (p/"9.999_Dhamma_Talk_viet.txt").write_bytes(vi)
            pin={"talk":"9.999","spans":"1","EN_sha256":hashlib.sha256(en).hexdigest(),"VI_sha256":hashlib.sha256(vi).hexdigest()}
            counts,issues=screen(read_pair(p,pin))
            self.assertEqual(counts["EXPLICIT_SPELLED_SOURCE"],2)
            self.assertFalse(any(i["rule"]=="BURMESE_OUTSIDE_EXPLICIT_MARKER" for i in issues))
            with self.assertRaises(ValueError):read_pair(p,dict(pin,spans="2"))
            with self.assertRaises(ValueError):read_pair(p,dict(pin,EN_sha256="0"*64))
    def test_recitation_does_not_suppress_later_burmese(self):
        body="[ORIGINAL RECITATION] စာသား\nAn unexplained စာ follows."
        counts,issues=screen({"P001":{"EN":body,"VI":body}})
        self.assertEqual(counts["KEEP_RECITATION_LINE"],2)
        self.assertEqual(sum(i["rule"]=="BURMESE_OUTSIDE_EXPLICIT_MARKER" for i in issues),2)

    @staticmethod
    def write_pair(p, talk, en_ids, vi_ids=None, pin_ids=None):
        vi_ids=en_ids if vi_ids is None else vi_ids
        pin_ids=en_ids if pin_ids is None else pin_ids
        pin={"talk":talk,"span_ids":";".join(pin_ids)}
        for lang,suffix,ids in (("EN","eng",en_ids),("VI","viet",vi_ids)):
            raw="".join(f"[{sid} {lang}]\nWord.\n[{sid} END]\n" for sid in ids).encode()
            (p/f"{talk}_Dhamma_Talk_{suffix}.txt").write_bytes(raw)
            pin[f"{lang}_sha256"]=hashlib.sha256(raw).hexdigest()
        return pin

    def test_all_id_families_exact_and_ordered(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            for ids in (["P001"],["C001"],["CNEW001"],["CTAIL001"],["P001","C001","CNEW001","CTAIL001"]):
                with self.subTest(ids=ids):
                    pin=self.write_pair(p,"9.999",ids)
                    parts=read_pair(p,pin)
                    self.assertEqual(list(parts),ids)
                    self.assertEqual([set(parts[i]) for i in ids],[{"EN","VI"}]*len(ids))
                    counts,issues=screen(parts)
                    self.assertFalse(issues)

    def test_reject_missing_extra_duplicate_reordered(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            cases=[
                (["P001","C001"],["P001","C001"],["P001"]), # formerly skipped C
                (["P001"],["P001"],["P001","C001"]),
                (["P001","C001"],["P001"],["P001","C001"]),
                (["C001","C001"],["C001","C001"],["C001"]),
                (["P001","CNEW001"],["CNEW001","P001"],["P001","CNEW001"]),
                (["P001","C001"],["P001","C001"],["P001","C001","C001"]),
                (["C001"],["C001"],["CX001"]),
            ]
            for en,vi,pin_ids in cases:
                with self.subTest(en=en,vi=vi,pin_ids=pin_ids):
                    pin=self.write_pair(p,"9.999",en,vi,pin_ids)
                    with self.assertRaises(ValueError):read_pair(p,pin)

    def test_cli_exit_and_coverage_not_zero_warning_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            clean=self.write_pair(p,"9.998",["C001","CNEW001"])
            blocked=self.write_pair(p,"9.999",["P001","C001"],pin_ids=["P001"])
            for n,pins,expected_rc in ((1,[clean],0),(2,[blocked],2),(3,[clean,blocked],2)):
                with self.subTest(n=n):
                    pinfile=p/f"pins{n}.csv"
                    with pinfile.open("w",encoding="utf-8",newline="") as f:
                        w=csv.DictWriter(f,fieldnames=list(clean));w.writeheader();w.writerows(pins)
                    source_before={f.name:f.read_bytes() for f in p.glob("*_Dhamma_Talk_*.txt")}
                    out=p/f"out{n}"
                    with patch.object(sys,"argv",["text_screen.py","--pins",str(pinfile),"--drafts",str(p),"--out",str(out)]):
                        self.assertEqual(main(),expected_rc)
                    with (out/"summary.csv").open(encoding="utf-8-sig") as f:
                        by_talk={r["talk"]:r for r in csv.DictReader(f)}
                    self.assertEqual(len(by_talk),len(pins))
                    if clean in pins:
                        self.assertEqual(by_talk["9.998"]["status"],"TEXT_SCREEN_ONLY")
                        self.assertEqual(by_talk["9.998"]["screened_span_ids"],"C001;CNEW001")
                        self.assertEqual(by_talk["9.998"]["expected_span_ids"],"C001;CNEW001")
                        self.assertEqual(by_talk["9.998"]["warnings"],"0")
                    if blocked in pins:
                        self.assertEqual(by_talk["9.999"]["status"],"BLOCK_SOURCE_OR_STRUCTURE")
                        self.assertEqual(by_talk["9.999"]["screened_span_ids"],"")
                        self.assertEqual(by_talk["9.999"]["warnings"],"")
                        self.assertEqual(by_talk["9.999"]["spans"],"0")
                        self.assertEqual(by_talk["9.999"]["expected_span_ids"],"P001")
                        self.assertTrue(by_talk["9.999"]["block_reason"])
                    self.assertEqual({f.name:f.read_bytes() for f in p.glob("*_Dhamma_Talk_*.txt")},source_before)

if __name__=="__main__":unittest.main()
