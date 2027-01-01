"""Synthetic text only. Each rule has cases it must fix and cases it must leave alone."""
import csv
import hashlib
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import aon_batch_text_review as q
import clean_drafts
from draft_rules import clean_talk, raw_numbers, said_in_row

RAW = "ဒါက စမ်းသပ်စာ ဖြစ်တယ်"
CITED = "It is firm 13, 15. It is calm 13, 15. It is clear 15, 16."


def one(en, vi="Câu thử.", raw=RAW, more=None):
    spans = {"P001": {"RAW": raw, "EN": en, "VI": vi}}
    if raw is None:
        del spans["P001"]["RAW"]
    spans.update(more or {})
    out, fixes, asks = clean_talk(spans)
    return out["P001"]["EN"], out["P001"]["VI"], [f["rule"] for f in fixes], [a["rule"] for a in asks if a["lang"] != "EN+VI"]


class Citations(unittest.TestCase):
    def test_shapes_that_are_removed(self):
        for text, want in [
            ("Right 13, 15? So 13, 15. Then 15-18, 20! End 13, 15", "Right? So. Then! End"),
            ("Right? 13, 15 So it is. 13, 15 Then it goes. 15, 16", "Right? So it is. Then it goes."),
            ('He said "yes" 13, 15. *Dāna* 13, 15. Gone 15–16…', 'He said "yes". *Dāna*. Gone…'),
            ("Word13, 15. Word13, 15. Word15, 16.", "Word. Word. Word."),
            ("A way 13, 15\\. A way 13, 15\\. A way 15, 16\\.", "A way. A way. A way."),
            ("One [1]. Two [1, 2]. Three \\[3-5\\].", "One. Two. Three."),
            ("Calm¹². Firm³.", "Calm. Firm."),
            ("Calm 5. Firm 5. Clear 5.", "Calm. Firm. Clear."),
            (CITED + " It ends 16.", "It is firm. It is calm. It is clear. It ends."),
        ]:
            with self.subTest(text=text):
                self.assertEqual(one(text)[0], want)

    def test_vietnamese_shapes(self):
        vi = "Vững rồi, phải không 7, 8? Tốt nhé 7, 8. Không có 7, 8. Buông bỏ 8, 9."
        self.assertEqual(one("x.", vi)[1], "Vững rồi, phải không? Tốt nhé. Không có. Buông bỏ.")

    def test_real_numbers_survive(self):
        for text in [
            "With 300,000 trees it grew. It was 2,500 years. About 1.5 hours.",
            "The bell rang at 12 minutes, then 18 minutes, then 24 minutes.",
            "The talk began at 3:15, 4:20, 5:30.",
            "He was 13. She was 15. They were 16.",
            "Read MN 10, 12. Read Dhp 1, 2. See verses 3, 4.",
            "In 1999, 2001, 2005. In 1999, 2001.",
            "Six or 6, 7 days. Then 6, 7 nights. Then 6, 7 meals.",
            "Two groups 5, 6.",
        ]:
            with self.subTest(text=text):
                got, _, fixed, _ = one(text)
                self.assertEqual(got, text)
                self.assertNotIn("CITATION", fixed)

    def test_burmese_evidence_wins(self):
        for raw in ("ဒါက ၁၃ နဲ့ ၁၅ ပါ", "ဆယ့်သုံး ဆယ့်ငါး လို့ ရေတယ်", "ဆယ့်သုံးခုနဲ့ ဆယ့်ငါးခု"):
            with self.subTest(raw=raw):
                got, _, fixed, asked = one("It is 13, 15. So firm 13, 15. Calm 13, 15. Clear 13, 15.", raw=raw)
                self.assertIn("firm 13, 15", got)
                self.assertNotIn("CITATION", fixed)
                self.assertIn("CITATION_UNSURE", asked)

    def test_counting_aloud_without_burmese_is_asked(self):
        text = "Breathe 1, 2, 3. Again 1, 2, 3. Slowly 1, 2, 3."
        got, _, fixed, asked = one(text, raw=None)
        self.assertEqual((got, fixed), (text, []))
        self.assertIn("CITATION_UNSURE", asked)

    def test_lone_group_needs_proof_from_the_same_talk(self):
        self.assertEqual(one("It stands 13, 15.")[3], ["CITATION_UNSURE"])
        more = {"P002": {"RAW": RAW, "EN": CITED, "VI": "Câu thử."}}
        self.assertEqual(one("It stands 13, 15.", more=more)[0], "It stands.")

    def test_proven_footnote_beats_the_word_before_it(self):
        self.assertEqual(one("It holds 15, 16. It stays 15, 16. They climb steps 15, 16. It grows 15, 16.")[0],
                         "It holds. It stays. They climb steps. It grows.")

    def test_burmese_numbers(self):
        self.assertEqual(raw_numbers("P004 သစ်ပင်၃သိန်း ၁၂မိနစ် ၂,၅၀၀"), {300000, 12, 2500})
        self.assertTrue(said_in_row([1, 2], "တစ် နှစ်"))
        self.assertFalse(said_in_row([13, 15], "တစ်ပင်"))


class OtherRules(unittest.TestCase):
    def test_headings_escapes_and_hidden_characters(self):
        en = "\ufeff**P001**\nIt is\u00a0calm\\.\n\n## ENGLISH"
        got, vi, fixed, _ = one(en, "Ti\u1ebfng Vie\u0323\u0302t\\!")
        self.assertEqual((got, vi), ("It is calm.", "Tiếng Việt!"))
        self.assertEqual({"UNICODE", "LEAKED_HEADING", "MARKDOWN_ESCAPE"}, set(fixed))

    def test_wrong_span_label_is_kept_and_asked(self):
        got, _, _, asked = one("**P009**\nText.")
        self.assertIn("P009", got)
        self.assertIn("SPAN_LABEL", asked)

    def test_note_about_another_span_is_asked(self):
        got, _, _, asked = one("Text.\n\n[P032 PRIVACY HOLD]")
        self.assertIn("P032", got)
        self.assertEqual(asked, ["SPAN_LABEL"])

    def test_normal_emphasis_and_words_are_kept(self):
        text = "*dāna* is **good**.\nEnglish is a language.\n[UNCERTAIN] word. [ORIGINAL RECITATION – PĀLI] Namo."
        self.assertEqual(one(text)[0], text)

    def test_burmese_source_and_inline_burmese_never_change(self):
        raw = "က\u200bခ၁၃\\. [1]"
        spans = {"P001": {"RAW": raw, "EN": "So UNCERTAIN: က\u200bခ [1].", "VI": "Vậy UNCERTAIN: က\u200bခ [1]."}}
        out, _, _ = clean_talk(spans)
        self.assertEqual(out["P001"]["RAW"], raw)
        self.assertEqual(out["P001"]["EN"], "So UNCERTAIN: က\u200bခ.")

    def test_people_are_asked_about_content(self):
        spans = {"P001": {"RAW": "၁၂ မိနစ် ၂ ခါ", "EN": "Ten minutes, two times. က here. " + "Say this long line again. " * 3,
                          "VI": "9 phút, hai lần. UNCERTAIN: က"}}
        out, fixes, asks = clean_talk(spans)
        self.assertEqual((out, fixes), (spans, []))
        self.assertEqual({"NUMBERS_EN_VI", "NUMBER_MISSING", "UNCERTAIN_COUNT", "BURMESE_LEFT", "REPEATED"}, {a["rule"] for a in asks})
        self.assertEqual({a["detail"] for a in asks if a["rule"] == "NUMBER_MISSING"}, {"EN: 12", "VI: 12"})

    def test_running_twice_changes_nothing(self):
        out, fixes, _ = clean_talk({"P001": {"RAW": RAW, "EN": "**P001**\n" + CITED, "VI": "Câu\\. Xong [2]."}})
        self.assertTrue(fixes)
        self.assertEqual(clean_talk(out)[:2], (out, []))


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def wave(self, name, span, en):
        d = self.root / name
        d.mkdir()
        data = f"== {span} RAW ==\n{RAW}\n\n== {span} EN ==\n{en}\n\n== {span} VI ==\nCâu thử.\n".encode()
        (d / "p.txt").write_bytes(data)
        (d / "m.json").write_text(json.dumps({"talk_id": "9.999", "allow_text_review": True, "review_mode": "TRILANGUAGE",
            "allowed_spans": [span], "held_spans": ["P032"], "packets": [{"path": "p.txt", "sha256": hashlib.sha256(data).hexdigest()}]}))
        return {"manifest": name + "/m.json", "sha256": hashlib.sha256((d / "m.json").read_bytes()).hexdigest()}

    def call(self, *args):
        err = io.StringIO()
        with patch.object(sys, "argv", ["clean_drafts.py", *map(str, args)]), redirect_stdout(io.StringIO()), redirect_stderr(err):
            return clean_drafts.main(), err.getvalue()

    def refs(self):
        r = self.root / "refs"
        r.mkdir(exist_ok=True)
        (r / "burmese_common_errors.tsv").write_text("misheard\tcorrected\n")
        for n in ("pali_to_en.tsv", "pali_to_vi.tsv"):
            (r / n).write_text("pali\ttarget\n")
        return r

    def test_dirty_packet_cannot_be_planned_and_cleaned_queue_can(self):
        waves = [self.wave("a", "P001", CITED), self.wave("b", "P002", "It stands 13, 15.")]
        (self.root / "queue.json").write_text(json.dumps({"waves": waves}))
        with self.assertRaisesRegex(q.Block, "clean_drafts.py"):
            q.build_plan(self.root / "a/m.json", self.refs(), 4096)
        before = (self.root / "a/p.txt").read_bytes()
        out = self.root / "clean"
        self.assertEqual(self.call("--queue", self.root / "queue.json", "--out", out)[0], 0)
        self.assertEqual((self.root / "a/p.txt").read_bytes(), before)
        for w in json.loads((out / "queue.json").read_text())["waves"]:
            plan, _, spans = q.build_plan(out / w["manifest"], self.refs(), 4096)
            self.assertEqual(plan["manifest"]["held_spans"], ["P032"])
            self.assertNotRegex(json.dumps(spans), r"13, 15")
        rows = list(csv.DictReader(io.StringIO((out / "clean_report.csv").read_text(encoding="utf-8-sig"))))
        self.assertEqual({r["action"] for r in rows}, {"FIXED"})
        self.assertEqual(self.call("--queue", self.root / "queue.json", "--out", out)[0], 2)

    def test_draft_files(self):
        for lang, text in (("EN", CITED), ("VI", "Vững 13, 15. Yên 13, 15. Rõ 15, 16.")):
            (self.root / (lang + ".txt")).write_text(f"Title 1.042\n[P001 {lang}]\n{text}\n[P001 END]\n", encoding="utf-8")
        out = self.root / "files"
        self.assertEqual(self.call("--en", self.root / "EN.txt", "--vi", self.root / "VI.txt", "--out", out)[0], 0)
        self.assertEqual((out / "VI.txt").read_text(encoding="utf-8"), "Title 1.042\n[P001 VI]\nVững. Yên. Rõ.\n[P001 END]\n")
        (self.root / "VI.txt").write_text("[P002 VI]\nX.\n[P002 END]\n")
        self.assertEqual(self.call("--en", self.root / "EN.txt", "--vi", self.root / "VI.txt", "--out", self.root / "no")[0], 2)


if __name__ == "__main__":
    unittest.main()
