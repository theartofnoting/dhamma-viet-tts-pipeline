import hashlib,tempfile,unittest
from pathlib import Path
from text_screen import read_pair,screen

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

if __name__=="__main__":unittest.main()
