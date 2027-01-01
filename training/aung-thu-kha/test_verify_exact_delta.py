import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from verify_exact_delta import verify, Reject

BASE = ("Header\n[P001 EN]\nA old phrase. [UNCERTAIN: odd]\n"
        "[ORIGINAL RECITATION AUDIO]\n[P001 END]\n"
        "[P002 EN]\nHeld body.\n[P002 END]\n")
def h(s): return hashlib.sha256(s.encode()).hexdigest()
def spec(before,after,edits,**kw):
    return {"before_sha256":h(before),"after_sha256":h(after),
            "allowed_spans":["P001"],"held_spans":["P002"],
            "edits":edits,**kw}
def edit(a,b,p="P001"):return {"span":p,"before":a,"after":b}
class VerifyTests(unittest.TestCase):
    def run_gate(self,b,a,s):return verify(b.encode(),a.encode(),s)
    def reject(self,b,a,s): 
        with self.assertRaises(Reject):self.run_gate(b,a,s)

    def test_exact_positive(self):
        c=BASE.replace("old phrase","new phrase")
        res=self.run_gate(BASE,c,spec(BASE,c,[edit("old phrase","new phrase")]))
        self.assertEqual(res["status"],"PASS_STRUCTURAL_DELTA_ONLY")
        self.assertEqual(res["semantic_source_audio_role_timing_rights_tts"],"NOT_CERTIFIED")

    def test_wrong_sha(self):
        c=BASE.replace("old phrase","new phrase");s=spec(BASE,c,[edit("old phrase","new phrase")])
        s["before_sha256"]="0"*64
        self.reject(BASE,c,s)

    def test_wrong_candidate_sha(self):
        c=BASE.replace("old phrase","new phrase");s=spec(BASE,c,[edit("old phrase","new phrase")])
        s["after_sha256"]="0"*64
        self.reject(BASE,c,s)

    def test_stale_before(self):
        c=BASE.replace("old phrase","new phrase")
        self.reject(BASE,c,spec(BASE,c,[edit("different old phrase","new phrase")]))

    def test_duplicate_occurrence(self):
        b=BASE.replace("old phrase","old phrase old phrase");c=b.replace("old phrase","new phrase",1)
        self.reject(b,c,spec(b,c,[edit("old phrase","new phrase")]))

    def test_overlapping_edits(self):
        c=BASE.replace("old phrase","new words")
        self.reject(BASE,c,spec(BASE,c,[edit("old phrase","new words"),edit("phrase","words")]))

    def test_extra_edit_outside_scope(self):
        c=BASE.replace("old phrase","new phrase").replace("Held body","Changed")
        self.reject(BASE,c,spec(BASE,c,[edit("old phrase","new phrase")]))

    def test_held_explicitly_forbidden(self):
        c=BASE.replace("Held body","Changed")
        self.reject(BASE,c,spec(BASE,c,[edit("Held body","Changed","P002")]))

    def test_held_overlap(self):
        c=BASE.replace("Held body","Changed");s=spec(BASE,c,[edit("Held body","Changed","P002")])
        s["allowed_spans"].append("P002");self.reject(BASE,c,s)

    def test_uncertainty_change_undeclared(self):
        c=BASE.replace("[UNCERTAIN: odd]","[UNCERTAIN: clearer]")
        self.reject(BASE,c,spec(BASE,c,[edit("[UNCERTAIN: odd]","[UNCERTAIN: clearer]")]))

    def test_declared_uncertainty_change(self):
        a,b="[UNCERTAIN: odd]","[UNCERTAIN: clearer]"
        c=BASE.replace(a,b)
        s=spec(BASE,c,[edit(a,b)],uncertainty_changes={"P001":{"before":[a],"after":[b]}})
        self.assertEqual(self.run_gate(BASE,c,s)["uncertainty_count_after"],1)

    def test_declared_append_marker(self):
        c=BASE.replace("old phrase","old phrase [UNCERTAIN: new caution]")
        s=spec(BASE,c,[edit("old phrase","old phrase [UNCERTAIN: new caution]")],
               uncertainty_changes={"P001":{"before":["[UNCERTAIN: odd]"],
               "after":["[UNCERTAIN: new caution]","[UNCERTAIN: odd]"]}})
        self.assertEqual(self.run_gate(BASE,c,s)["uncertainty_count_after"],2)

    def test_uncertainty_removal_even_declared(self):
        c=BASE.replace("[UNCERTAIN: odd]","clear")
        s=spec(BASE,c,[edit("[UNCERTAIN: odd]","clear")],
               uncertainty_changes={"P001":{"before":["[UNCERTAIN: odd]"],"after":[]}})
        self.reject(BASE,c,s)

    def test_recitation_changed(self):
        c=BASE.replace("[ORIGINAL RECITATION AUDIO]","[ORIGINAL RECITATION]")
        self.reject(BASE,c,spec(BASE,c,[edit("[ORIGINAL RECITATION AUDIO]","[ORIGINAL RECITATION]")]))

    def test_id_changed(self):
        c=BASE.replace("P002","P003")
        self.reject(BASE,c,spec(BASE,c,[edit("old phrase","new phrase")]))

    def test_escape_headers_and_markers(self):
        b="\\[P001\\]\nold phrase \\[UNCERTAIN: odd\\]\n\\[ORIGINAL RECITATION AUDIO\\]\n\\[P002\\]\nHold\n"
        c=b.replace("old phrase","new phrase")
        self.assertEqual(self.run_gate(b,c,spec(b,c,[edit("old phrase","new phrase")]))["uncertainty_count_before"],1)

    def test_no_end_rejected(self):
        b=BASE.replace("[P001 END]\n","");c=b.replace("old phrase","new phrase")
        self.reject(b,c,spec(b,c,[edit("old phrase","new phrase")]))

    def test_reverse_duplicate_rejected(self):
        b=BASE.replace("A old phrase.","A old phrase. new phrase.")
        c=b.replace("old phrase","new phrase")
        self.reject(b,c,spec(b,c,[edit("old phrase","new phrase")]))

    def test_cli_nonzero_on_block(self):
        with tempfile.TemporaryDirectory() as d:
            files=[Path(d)/n for n in ("a.txt","b.txt","s.json")]
            c=BASE.replace("old phrase","new phrase")
            files[0].write_bytes(BASE.encode());files[1].write_bytes(c.encode())
            s=spec(BASE,c,[edit("old phrase","new phrase")]);s["before_sha256"]="0"*64
            files[2].write_text(json.dumps(s),encoding="utf-8")
            p=subprocess.run([sys.executable,str(Path(__file__).with_name("verify_exact_delta.py")),*map(str,files)],capture_output=True,text=True)
            self.assertEqual(p.returncode,1)
            self.assertEqual(json.loads(p.stdout)["status"],"BLOCK")

if __name__=="__main__": unittest.main()
