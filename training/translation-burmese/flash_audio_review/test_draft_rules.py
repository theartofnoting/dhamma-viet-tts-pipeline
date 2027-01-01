"""Synthetic text only. Each rule has cases it must fix and cases it must leave alone."""
import csv
import hashlib
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

import aon_batch_text_review as q
import clean_drafts
from draft_rules import clean_talk, raw_numbers, said_in_row, spoken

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
            ("One [6]. Two [6, 2]. Three \\[3-5\\].", "One. Two. Three."),
            ("Calm¹². Firm³. Clear⁴.", "Calm. Firm. Clear."),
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
        self.assertEqual(out["P001"]["EN"], "So UNCERTAIN: က\u200bခ [1].")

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


EN18 = "Know [18] that thing. UNCERTAIN: perhaps."
VI18 = "Biết [18] điều ấy. UNCERTAIN: có lẽ."
RAW88 = "၈၈ ဟု ဆိုသည်"
NOTED = "It is firm [3]. It is calm [4]. It is clear [5]."
NOTED_VI = "Vững rồi [3]. Yên rồi [4]. Rõ rồi [5]."


class BracketedRealNumbers(unittest.TestCase):
    def check(self, en, vi, raw=RAW88, more=None):
        spans = {"P001": {"EN": en, "VI": vi}}
        if raw is not None:
            spans["P001"]["RAW"] = raw
        spans.update(more or {})
        out, fixes, asks = clean_talk(spans)
        self.assertEqual((out["P001"]["EN"], out["P001"]["VI"]), (en, vi))
        self.assertEqual([f for f in fixes if f["span"] == "P001" and f["rule"] == "CITATION"], [])
        self.assertEqual({a["lang"] for a in asks if a["span"] == "P001" and a["rule"] == "CITATION_UNSURE"}, {"EN", "VI"})
        return asks

    def test_number_in_mid_sentence_is_kept_in_both_languages(self):
        proven = {"P002": {"RAW": RAW, "EN": NOTED, "VI": NOTED_VI}}
        same = {"P002": {"RAW": RAW, "EN": NOTED.replace("[3]", "[18]"), "VI": NOTED_VI.replace("[3]", "[18]")}}
        bare = {"P002": {"RAW": RAW, "EN": "It is firm 18, 19. It is calm 18, 19. It is clear 18, 19.", "VI": NOTED_VI}}
        for more in (None, proven, same, bare):
            for raw in (RAW88, RAW, None):
                with self.subTest(more=more, raw=raw):
                    self.check(EN18, VI18, raw, more)

    def test_number_at_a_clause_end_with_other_burmese_number_is_kept(self):
        more = {"P002": {"RAW": RAW, "EN": NOTED.replace("[3]", "[18]"), "VI": NOTED_VI.replace("[3]", "[18]")}}
        asks = self.check("We know [18]. UNCERTAIN: perhaps.", "Ta biết [18]. UNCERTAIN: có lẽ.", more=more)
        self.assertIn("88", " ".join(a["detail"] for a in asks if a["rule"] == "CITATION_UNSURE"))

    def test_burmese_says_the_number(self):
        more = {"P002": {"RAW": RAW, "EN": NOTED, "VI": NOTED_VI}}
        for raw in ("ဒါက ၁၈ ပါ", "ဆယ့်ရှစ် ပါး"):
            with self.subTest(raw=raw):
                self.check("We know [18]. Done.", "Ta biết [18]. Xong.", raw, more)
                bare = "Firm 18. Calm 18. Clear 18."
                self.assertEqual(one(bare, bare, raw, more)[:2], (bare, bare))

    def test_proven_footnotes_are_still_removed(self):
        self.assertEqual(one(NOTED, NOTED_VI)[:2], ("It is firm. It is calm. It is clear.", "Vững rồi. Yên rồi. Rõ rồi."))
        self.assertEqual(one("Firm⁶. Calm². Clear³.")[0], "Firm. Calm. Clear.")
        self.assertEqual(one("Firm [6][2]. Calm [3].")[0], "Firm. Calm.")
        spread = {f"P00{i}": {"RAW": RAW, "EN": f"It is firm [{i}].", "VI": "Câu thử."} for i in (2, 3)}
        self.assertEqual(one("It is calm [6].", more=spread)[0], "It is calm.")
        self.assertEqual(one("It is calm【4†source】 today【12†L3-L9】.")[0], "It is calm today.")
        self.assertEqual(one("Firm【6】. Calm【2】. Clear【3】.")[0], "Firm. Calm. Clear.")

    def test_unproven_or_measured_numbers_are_kept(self):
        for text in ["We know [18].", "An area of one km² here.", "Nine m² of floor.", "Read the verse [3]. Then rest."]:
            with self.subTest(text=text):
                got, _, fixed, _ = one(text)
                self.assertEqual((got, fixed), (text, []))
        self.assertEqual(one("We know [18].")[3], ["CITATION_UNSURE"])
        got = one(NOTED + " It is one km².")[0]
        self.assertTrue(got.endswith("It is one km²."))

    def test_spaced_list_in_brackets(self):
        self.assertEqual(one("It is firm [ 13, 15 ].")[0], "It is firm [ 13, 15 ].")
        three = "Firm [ 13, 15 ]. Calm [ 13, 15 ]. Clear [ 15, 16 ]."
        self.assertEqual(one(three)[0], "Firm. Calm. Clear.")

    def test_whole_talk_burmese_holds_a_look_alike_number(self):
        en = "One line [6]. Two line [2]. Three line [3]. Four line [4]. He keeps them [18]."
        spans = {"P001": {"EN": en, "VI": en}}
        out, _, asks = clean_talk(spans, "စမ်းသပ် ၈၈ ပါး")
        for lang in ("EN", "VI"):
            self.assertEqual(out["P001"][lang], "One line. Two line. Three line. Four line. He keeps them [18].")
        self.assertEqual({a["lang"] for a in asks if a["rule"] == "CITATION_UNSURE" and "88" in a["detail"]}, {"EN", "VI"})
        # An unrelated missing number, or one the talk's draft does have elsewhere, holds nothing.
        clean = "One line. Two line. Three line. Four line. He keeps them."
        self.assertEqual(clean_talk(spans, "စမ်းသပ် ၇၅ ပါး")[0]["P001"]["EN"], clean)
        more = dict(spans, P002={"EN": "There are 88 here.", "VI": "Có 88 ở đây."})
        self.assertEqual(clean_talk(more, "စမ်းသပ် ၈၈ ပါး")[0]["P001"]["EN"], clean)

    def test_both_languages_give_the_same_answer(self):
        en, vi = "We know [18] well. Firm [3]. Calm [4].", "Ta biết [18]. Vững [3]. Yên [4]."
        for langs in (("EN", "VI"), ("VI", "EN")):
            with self.subTest(langs=langs):
                texts = {"EN": en + " Clear [5].", "VI": vi + " Rõ [5]."}
                out, _, asks = clean_talk({"P001": {"RAW": RAW, **{k: texts[k] for k in langs}}})
                self.assertEqual(out["P001"]["EN"], "We know [18] well. Firm. Calm. Clear.")
                self.assertEqual(out["P001"]["VI"], "Ta biết [18]. Vững. Yên. Rõ.")
                self.assertIn(("VI", "bản kia giữ số này"), {(a["lang"], a["detail"]) for a in asks})
                self.assertEqual(clean_talk(out)[:2], (out, []))
        # One side without enough proof keeps its numbers, so the other side keeps them too.
        spans = {"P001": {"RAW": RAW, "EN": NOTED, "VI": "Vững rồi [3]. Yên rồi [4]."}}
        out, _, asks = clean_talk(spans)
        self.assertEqual(out["P001"]["EN"], "It is firm [3]. It is calm [4]. It is clear.")

    def test_one_run_is_enough(self):
        for en, want in [
            ("Calm 13, 15 [3]. Firm 13, 15 [3]. Clear 13, 15 [5].", "Calm. Firm. Clear."),
            ("Calm [3] 13, 15. Firm [3] 13, 15. Clear [5] 13, 15.", "Calm. Firm. Clear."),
            ("Calm. [3] 13, 15 Firm. [4] 13, 15 Clear. [5] 13, 15", "Calm. Firm. Clear."),
        ]:
            with self.subTest(en=en):
                out, _, _ = clean_talk({"P001": {"RAW": RAW, "EN": en}})
                self.assertEqual(out["P001"]["EN"], want)
                self.assertEqual(clean_talk(out)[:2], (out, []))

    def test_frequency_alone_never_removes_a_number(self):
        def three(a, b, c, lead):
            gap = "" if a == "¹²" else " "  # a superscript is written against its word
            return f"{lead[0]}{gap}{a}. {lead[1]}{gap}{b}. {lead[2]}{gap}{c}."
        en_lead = ("The monks came", "The nuns sang", "Novices sat quietly")
        vi_lead = ("Chư tăng đến đông", "Ni chúng hát vang", "Sa-di ngồi yên")
        cases = [
            ("digits", ("[12]", "[25]", "[40]"), "၁၂ ၂၅ ၄၀"),
            ("words", ("[12]", "[25]", "[40]"), "ဆယ့်နှစ် နှစ်ဆယ့် ငါး လေးဆယ်"),
            ("one digit words", ("[5]", "[8]", "[4]"), "ငါးပါး ရှစ်ပါး လေးပါး"),
            ("wa for zero", ("[5]", "[8]", "[10]"), "၅ ၈ ၁ဝ"),
            ("hundreds", ("[227]", "[150]", "[300]"), "နှစ်ရာ့နှစ်ဆယ့်ခုနစ်"),
            ("no Burmese", ("[12]", "[25]", "[40]"), None),
            ("bare, no Burmese", ("12, 25", "12, 25", "12, 25"), None),
            ("bare single, no Burmese", ("12", "12", "12"), None),
            ("superscripts, no Burmese", ("¹²", "²⁵", "⁴⁰"), None),
        ]
        for name, nums, raw in cases:
            for own in (True, False):
                with self.subTest(name=name, own=own):
                    en, vi = three(*nums, en_lead), three(*nums, vi_lead)
                    spans = {"P001": {"EN": en, "VI": vi}}
                    if own and raw:
                        spans["P001"]["RAW"] = raw
                    out, fixes, asks = clean_talk(spans, None if own else raw)
                    self.assertEqual((out["P001"]["EN"], out["P001"]["VI"]), (en, vi))
                    self.assertEqual(fixes, [])
                    if name != "bare single, no Burmese":
                        self.assertEqual({a["lang"] for a in asks if a["rule"] == "CITATION_UNSURE"}, {"EN", "VI"})

    def test_number_one_is_never_proven_absent(self):
        # Colloquial တပါး says "one" without တစ်.
        self.check("The monks came [1]. The nuns sang [1]. Novices sat quietly [1].",
                   "Chư tăng đến đông [1]. Ni chúng hát vang [1]. Sa-di ngồi yên [1].", "တပါး ဟု ဆိုသည်")

    def test_footnotes_the_burmese_does_not_contain_are_still_removed(self):
        for own in (True, False):
            with self.subTest(own=own):
                spans = {"P001": {"EN": NOTED, "VI": NOTED_VI}}
                if own:
                    spans["P001"]["RAW"] = RAW
                out = clean_talk(spans, None if own else RAW)[0]
                self.assertEqual((out["P001"]["EN"], out["P001"]["VI"]),
                                 ("It is firm. It is calm. It is clear.", "Vững rồi. Yên rồi. Rõ rồi."))

    def test_letter_wa_typed_for_zero(self):
        self.assertEqual(raw_numbers("၁ဝ ၂ဝဝ ၃ဝ။"), {10, 200, 30})
        for raw in ("၅ဝါ", "၅ဝင်", "၅ဝယ်", "၅ဝတ္ထု", "၅ဝန်"):
            with self.subTest(raw=raw):
                self.assertEqual(raw_numbers(raw), {5})

    def test_mixed_text_twice(self):
        spans = {"P001": {"RAW": RAW88, "EN": NOTED + " " + EN18 + " " + CITED + "【4†source】", "VI": VI18}}
        out, fixes, _ = clean_talk(spans)
        self.assertTrue(fixes)
        self.assertIn("[18]", out["P001"]["EN"])
        self.assertEqual(clean_talk(out)[:2], (out, []))


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def wave(self, name, span, en, vi="Câu thử."):
        d = self.root / name
        d.mkdir()
        data = f"== {span} RAW ==\n{RAW}\n\n== {span} EN ==\n{en}\n\n== {span} VI ==\n{vi}\n".encode()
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

    def test_draft_files_keep_a_real_bracket_number(self):
        en = f"[P001 EN]\n{EN18}\n[P001 END]\n[P002 EN]\n{NOTED}\n[P002 END]\n"
        vi = f"[P001 VI]\n{VI18}\n[P001 END]\n[P002 VI]\n{NOTED_VI}\n[P002 END]\n"
        for name, text in (("EN", en), ("VI", vi), ("RAW", RAW88)):
            (self.root / (name + ".txt")).write_text(text, encoding="utf-8")
        out = self.root / "files"
        self.assertEqual(self.call("--en", self.root / "EN.txt", "--vi", self.root / "VI.txt",
                                   "--raw", self.root / "RAW.txt", "--out", out)[0], 0)
        for lang, kept in (("EN", EN18), ("VI", VI18)):
            got = (out / (lang + ".txt")).read_text(encoding="utf-8")
            self.assertIn(kept, got)
            self.assertNotIn("[3]", got)
        rows = list(csv.DictReader(io.StringIO((out / "clean_report.csv").read_text(encoding="utf-8-sig"))))
        self.assertEqual({r["lang"] for r in rows if r["rule"] == "CITATION_UNSURE"}, {"EN", "VI"})

    def test_draft_files(self):
        for lang, text in (("EN", CITED), ("VI", "Vững 13, 15. Yên 13, 15. Rõ 15, 16.")):
            (self.root / (lang + ".txt")).write_text(f"Title 1.042\n[P001 {lang}]\n{text}\n[P001 END]\n", encoding="utf-8")
        (self.root / "RAW.txt").write_text(RAW, encoding="utf-8")
        out = self.root / "files"
        self.assertEqual(self.call("--en", self.root / "EN.txt", "--vi", self.root / "VI.txt",
                                   "--raw", self.root / "RAW.txt", "--out", out)[0], 0)
        self.assertEqual((out / "VI.txt").read_text(encoding="utf-8"), "Title 1.042\n[P001 VI]\nVững. Yên. Rõ.\n[P001 END]\n")
        (self.root / "VI.txt").write_text("[P002 VI]\nX.\n[P002 END]\n")
        self.assertEqual(self.call("--en", self.root / "EN.txt", "--vi", self.root / "VI.txt", "--out", self.root / "no")[0], 2)


def noted_text(words, marks):
    """Invented sentences, each ending in one of the marks."""
    return " ".join(f"{words[i % len(words)]} {m}." for i, m in enumerate(marks))


class Regression(unittest.TestCase):
    """Fixed cases the owner asked for, so later rule changes cannot break what already works."""
    EN = ("The garden is green", "The bell rings softly", "Rain falls gently")
    VI = ("Khu vườn xanh mát", "Tiếng chuông ngân khẽ", "Mưa rơi nhè nhẹ")
    setUp, wave, refs, call = Command.setUp, Command.wave, Command.refs, Command.call

    def run_span(self, en, vi, raw=RAW):
        spans = {"P001": {"RAW": raw, "EN": en, "VI": vi}}
        out, fixes, asks = clean_talk(spans)
        return (out["P001"], [f for f in fixes if f["rule"] == "CITATION"],
                [a for a in asks if a["rule"] == "CITATION_UNSURE"])

    def lacks(self, raw, *nums):
        heard = re.sub(r"\s", "", raw)
        for n in nums:
            self.assertNotIn(n, raw_numbers(raw))
            self.assertNotRegex(heard, spoken(n))

    def test_dirty_draft_a_paid_model_once_passed(self):
        self.lacks(RAW, 3, 5, 6)
        marks = ["3, 5"] * 3 + ["3, 5, 6"] + ["5, 6"] * 6
        en, vi = noted_text(self.EN, marks), noted_text(self.VI, marks)
        out, fixes, asks = self.run_span(en, vi)
        self.assertEqual((len(fixes), asks), (20, []))
        self.assertNotRegex(out["EN"] + out["VI"], r"\d")
        self.wave("a", "P001", en, vi)
        with self.assertRaisesRegex(q.Block, "clean_drafts.py"):
            q.build_plan(self.root / "a/m.json", self.refs(), 4096)

    def test_languages_with_uneven_footnotes(self):
        self.lacks(RAW, 20, 21, 22)
        marks = ["20, 21"] * 8 + ["20-22"] + ["21, 22"] * 2
        out, fixes, asks = self.run_span(noted_text(self.EN, marks), noted_text(self.VI, marks[1:]))
        self.assertEqual((len(fixes), asks), (21, []))
        self.assertNotRegex(out["EN"] + out["VI"], r"\d")
        marks = [f"[{m}]" for m in marks]
        out, fixes, asks = self.run_span(noted_text(self.EN, marks), noted_text(self.VI, marks[1:]))
        self.assertEqual(len(fixes) + len(asks), 21)
        left = {lang: re.findall(r"\[[^\]]*\]", out[lang]) for lang in ("EN", "VI")}
        self.assertEqual(len(left["EN"]) + len(left["VI"]), len(asks))
        self.assertEqual(set(left["EN"]), set(left["VI"]))
        gone = {lang: {f["removed"].strip() for f in fixes if f["lang"] == lang} for lang in ("EN", "VI")}
        self.assertEqual(gone["EN"], gone["VI"])

    def test_real_numbers_stay_while_footnotes_go(self):
        for raw in ("၄သိန်း ၁၀ ၁၅", "၄သိန်း ဆယ် ဆယ့်ငါး"):
            with self.subTest(raw=raw):
                self.lacks(raw, 20, 21, 22)
                texts, want = {}, {}
                for lang, w, big in (("EN", self.EN, "400,000"), ("VI", self.VI, "400.000")):
                    real = f"{w[0]} {big}. {w[1]} 10. {w[2]} 15. {w[0]} 10, 15. {w[1]} [10]. {w[2]} [15]."
                    texts[lang] = real + " " + noted_text(w, ["20, 21"] * 3 + ["[22]"] * 3)
                    want[lang] = real + " " + " ".join(f"{w[i % 3]}." for i in range(6))
                out, fixes, _ = self.run_span(texts["EN"], texts["VI"], raw)
                self.assertEqual((out["EN"], out["VI"]), (want["EN"], want["VI"]))
                self.assertEqual(len(fixes), 12)


if __name__ == "__main__":
    unittest.main()
