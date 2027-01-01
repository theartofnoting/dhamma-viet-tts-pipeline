"""Synthetic tests only: invented Burmese-alphabet strings, a generated tone, fake engines."""
import base64
import contextlib
import csv
import io
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import error_router as router
import gemini_listen as gem
import run_error_job as run
import tinyasr_check as tiny
from aon_batch_text_review import Block, private_csv, sha

sys.path.insert(0, str(HERE.parents[2]))
from pipeline.common import parse_timestamp_to_seconds

RNG = random.Random(7)
LETTERS = [chr(c) for c in range(0x1000, 0x1021)]


def words_of(count):
    return ["".join(RNG.choice(LETTERS) for _ in range(6)) for _ in range(count)]


# 100 s of audio: P001 at 0-30 s, held P002 at 40-55 s (never in any input), P003 at 60-90 s.
SPAN1, SPAN3 = words_of(30), words_of(30)
RAW1 = " ".join(SPAN1[:15]) + "\u104b " + " ".join(SPAN1[15:]) + "\u104b"
RAW3 = " ".join(SPAN3)
ASR = [{"text": w, "start": s + i, "end": s + i + 1} for s, span in ((0, SPAN1), (60, SPAN3)) for i, w in enumerate(span)]
RANGES = [[0, 35], [58, 95]]
HEAD = router.EN_HEADER
ROWS = [
    ["9.999", "P001", "UNCERTAIN", "HIGH", "EN", SPAN1[10], "", "check"],
    ["9.999", "P001", "MEANING", "LOW", "EN", "old wording here", "new wording here", "tone"],
    ["9.999", "P001", "CITATION", "LOW", "EN", "text 12", "text", "footnote"],
    ["9.999", "P003", "OMISSION", "LOW", "EN", "", "", "missing"],
    ["9.999", "P003", "MYSTERY", "LOW", "EN", "x", "y", "z"],
    ["9.999", "P002", "MEANING", "LOW", "EN", "SECRET-HELD-SENTENCE-ONE", "a", "b"],
    ["9.999", "P003", "NUMBERS", "LOW", "EN", "7", "8", SPAN3[20]],
]


def tone(path, seconds):
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "none"))
        w.writeframes(b"".join((1000 if i % 40 < 20 else -1000).to_bytes(2, "little", signed=True) for i in range(16000)) * seconds)


def make_job(root, rows=ROWS, header=HEAD, audio=True, **change):
    root.mkdir(parents=True, exist_ok=True)
    (root / "wave").mkdir(exist_ok=True)
    packet = "".join(f"== {s} {lang} ==\n{text}\n" for s, raw in (("P001", RAW1), ("P003", RAW3))
                     for lang, text in (("RAW", raw), ("EN", "draft"), ("VI", "draft")))
    (root / "wave/packet.txt").write_text(packet, encoding="utf-8")
    manifest = {"talk_id": "9.999", "allow_text_review": True, "allowed_spans": ["P001", "P003"], "held_spans": ["P002"],
                "packets": [{"path": "packet.txt", "sha256": sha((root / "wave/packet.txt").read_bytes())}]}
    (root / "wave/manifest.json").write_text(json.dumps(manifest))
    with (root / "errors.csv").open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([header, *rows])
    files = {"errors": "errors.csv", "manifest": "wave/manifest.json"}
    if audio:
        tone(root / "talk.wav", 100)
        files["audio"] = "talk.wav"
    scope = {"talk_id": "9.999", "goal": "test", "allowed_spans": ["P001", "P003"], "held_spans": ["P002"],
             "allowed_audio_ranges": RANGES, "max_usd": 1,
             "files": {k: {"path": v, "sha256": sha((root / v).read_bytes())} for k, v in files.items()}}
    scope.update(change)
    (root / "scope.json").write_text(json.dumps(scope))
    return root


class FakeASR:
    """First the two allowed ranges, then one answer per clip."""

    def __init__(self, clip_words=()):
        self.calls, self.clip_words = [], list(clip_words)

    def __call__(self, pcm, open_vad=False):
        self.calls.append((len(pcm) // 4 / 16000, open_vad))
        if open_vad:
            return [{"text": w, "start": 0, "end": 1} for w in self.clip_words]
        seconds = len(pcm) // 4 / 16000
        first = abs(seconds - 35) < 1
        return [dict(w, start=w["start"] - (0 if first else 58), end=w["end"] - (0 if first else 58))
                for w in ASR if (w["start"] < 40) == first]


class FakeGemini:
    def __init__(self, heard="", bad=0, tier="flex", extra=None, fail=False):
        self.bodies, self.heard, self.bad, self.tier, self.extra, self.fail = [], heard, bad, tier, extra or {}, fail

    def __call__(self, model, body, key):
        self.bodies.append(body)
        if self.fail:
            raise OSError("network")
        echo = json.loads(body["contents"][0]["parts"][1]["text"].rsplit("\n", 1)[1])
        answer = dict(echo, heard=self.heard, unclear=False, **self.extra)
        if len(self.bodies) <= self.bad:
            answer["error_id"] = "wrong"
        return ({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(answer)}]}}],
                 "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 100}}, self.tier)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.job = make_job(self.tmp / "job")
        self.out = self.tmp / "out"
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def run_job(self, asr=None, gemini=None, out=None, job=None, **kw):
        asr = asr or FakeASR()
        kw.setdefault("max_usd", 1.0)
        kw.setdefault("max_calls", 100)
        return run.run_job(job or self.job, out or self.out, engine=lambda: asr, call=gemini or FakeGemini(), **kw)

    def table(self, out=None):
        return {r["Mã lỗi"]: r for r in read_csv((out or self.out) / "bang_viec.csv")}

    def row(self, number, out=None):
        return self.table(out)[router.parse_errors((self.job / "errors.csv").read_bytes(), "9.999")[number]["id"]]


class ScopeTests(Base):
    def lanes(self, rows):
        job = router.load_job(make_job(self.tmp / "lanes", rows))
        return [r["lane"] for r in router.route(job["rows"], job["scope"], job["texts"])]

    def test_s1_every_pin_is_checked_before_work(self):
        for name in ("errors.csv", "wave/manifest.json", "talk.wav", "wave/packet.txt"):
            job = make_job(self.tmp / sha(name.encode()))
            (job / name).write_bytes((job / name).read_bytes() + b" ")
            with self.assertRaisesRegex(Block, "SHA256", msg=name):
                router.load_job(job)

    def test_s2_outside_held_and_other_talk_are_kept_private(self):
        base = ["9.999", "P001", "MEANING", "LOW", "EN", "before text", "after", "why"]
        change = lambda i, v: base[:i] + [v] + base[i + 1:]
        rows = [change(1, "P004"), change(1, "P002"), change(0, "9.998"), change(7, "see P002"),
                change(7, "SECRET-HELD-SENTENCE-ONE again"), ROWS[5]]
        self.assertEqual(self.lanes(rows), ["GIU_RIENG"] * 6)

    def test_s2_private_rows_are_blank_everywhere_and_never_sent(self):
        asr, g = FakeASR(), FakeGemini()
        self.run_job(asr, g)
        for path in self.out.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"SECRET-HELD", path.read_bytes(), path.name)
        held = self.row(5)
        self.assertEqual([held[k] for k in ("Chữ hiện tại", "Đề xuất", "Lý do", "Bản Miến gốc")], [""] * 4)

    def test_s3_every_row_once_with_stable_id(self):
        rows = [ROWS[1], ROWS[1]]
        job = router.load_job(make_job(self.tmp / "twice", rows))
        self.assertEqual(len({r["id"] for r in job["rows"]}), 2)
        self.assertEqual([r["id"] for r in job["rows"]], [r["id"] for r in router.load_job(self.tmp / "twice")["rows"]])
        self.run_job()
        self.assertEqual(len(read_csv(self.out / "bang_viec.csv")), len(ROWS))
        stage = self.out / "stage_gemini.json"
        data = json.loads(stage.read_text())
        data["results"].pop()
        stage.write_text(json.dumps(data))
        with self.assertRaisesRegex(Block, "count"):
            run.stage_report(self.job, self.out)

    def test_s4_no_input_changes_and_no_approval_word(self):
        before = {p: p.read_bytes() for p in self.job.rglob("*") if p.is_file()}
        self.run_job()
        self.assertEqual(before, {p: p.read_bytes() for p in self.job.rglob("*") if p.is_file()})
        text = (self.out / "bang_viec.csv").read_text(encoding="utf-8-sig") + (self.out / "tom_tat.json").read_text()
        for word in ("PASS", "APPROVED", "ĐÃ DUYỆT"):
            self.assertNotIn(word, text.upper())

    def test_s5_ranges_are_mandatory_with_held_spans(self):
        with self.assertRaisesRegex(Block, "mandatory"):
            router.load_job(make_job(self.tmp / "nor", allowed_audio_ranges=None))

    def test_s5_only_allowed_audio_is_read_and_clips_stay_inside(self):
        asr = FakeASR()
        self.run_job(asr)
        self.assertEqual([s for s, vad in asr.calls if not vad], [35.0, 37.0])
        clips = [c for x in json.loads((self.out / "stage_asr.json").read_text())["results"] for c in x.get("clips", [])]
        self.assertTrue(clips)
        for c in clips:
            area = {"P001": (0, 30), "P003": (60, 90)}[c["span"]]
            self.assertTrue(area[0] <= c["a"] < c["b"] <= area[1] and c["b"] - c["a"] <= 30)
        with self.assertRaisesRegex(Block, "outside"):
            tiny.hear(30, 45, "P001", {}, RANGES, [], asr)
        with self.assertRaisesRegex(Block, "outside"):
            gem.listen([("E", {"a": 36, "b": 40})], None, "x", RANGES, self.tmp, 1, 1, None, FakeGemini())
        with self.assertRaisesRegex(Block, "past the end"):
            self.run_job(out=self.tmp / "o2", job=make_job(self.tmp / "long", allowed_audio_ranges=[[0, 500]]))

    def test_manifest_cannot_widen_the_scope(self):
        with self.assertRaisesRegex(Block, "outside the scope"):
            router.load_job(make_job(self.tmp / "narrow", allowed_spans=["P001"]))


class ContextAndMoneyTests(Base):
    def test_c1_scope_change_between_stages_blocks(self):
        self.out.mkdir()
        run.stage_route(self.job, self.out)
        scope = json.loads((self.job / "scope.json").read_text())
        scope["goal"] = "changed"
        (self.job / "scope.json").write_text(json.dumps(scope))
        with self.assertRaisesRegex(Block, "scope changed"):
            run.stage_asr(self.job, self.out, None)

    def test_c2_one_request_holds_one_clip_and_nothing_else(self):
        g = FakeGemini()
        asr = FakeASR(["ဟဟဟဟဟဟ"])
        self.run_job(asr, g)
        self.assertEqual(len(g.bodies), 2)
        for body in g.bodies:
            parts = body["contents"][0]["parts"]
            self.assertEqual((len(body["contents"]), len(parts), body["serviceTier"]), (1, 2, "flex"))
            text = parts[1]["text"]
            self.assertTrue(text.startswith(gem.INSTRUCTION))
            self.assertEqual(set(json.loads(text.split("\n", 1)[1])), {"error_id", "clip_sha256"})
            for secret in [*SPAN1, *SPAN3, "ဟဟဟဟဟဟ", "draft", "wording"]:
                self.assertNotIn(secret, text)
            self.assertEqual(body["generationConfig"]["maxOutputTokens"], 2048)
            self.assertEqual(body["generationConfig"]["thinkingConfig"], {"thinkingLevel": "LOW"})

    def test_c3_bad_answer_is_held_and_never_retried(self):
        for i, g in enumerate((FakeGemini(bad=9), FakeGemini(extra={"startSec": 3}))):
            out = self.tmp / f"bad{i}"
            self.run_job(gemini=g, out=out)
            self.assertIn("HOLD", self.row(0, out)["Trạng thái"])
            self.assertEqual(self.row(0, out)["Gemini nghe"], "")
            again = FakeGemini()
            run.stage_gemini(self.job, out, 1.0, 100, None, again)
            self.assertEqual(again.bodies, [])

    def test_m1_money_and_call_caps(self):
        for i, kw in enumerate(({"max_usd": 0.0}, {"max_calls": 0}, {"max_usd": 0.000001})):
            g = FakeGemini()
            self.run_job(gemini=g, out=self.tmp / f"m{i}", **kw)
            self.assertEqual(g.bodies, [], kw)
        g = FakeGemini()
        self.run_job(gemini=g, out=self.tmp / "zero", job=make_job(self.tmp / "z", max_usd=0))
        self.assertEqual(g.bodies, [])
        g = FakeGemini()
        self.run_job(gemini=g, max_calls=1)
        self.assertEqual(len(g.bodies), 1)

    def test_m1_only_open_errors_reach_gemini(self):
        g = FakeGemini()
        with mock.patch.object(tiny, "distance", return_value=0.0):
            self.run_job(FakeASR(["ကကက"]), g)
        self.assertEqual(g.bodies, [])
        self.assertIn("KHOP", self.row(0)["Trạng thái"])
        self.assertIn("NGUOI_XEM", self.row(0)["Nhánh xử lý"])

    def test_m2_receipt_first_and_never_twice(self):
        seen = []

        def call(model, body, key):
            seen.append([json.loads(p.read_text())["state"] for p in (self.out / "receipts").glob("*.json")])
            raise OSError("ambiguous")

        self.run_job(gemini=call)
        self.assertEqual(seen, [["STARTED"]])  # written before the call; nothing more sent after a failure
        g = FakeGemini()
        run.stage_gemini(self.job, self.out, 1.0, 100, None, g)
        self.assertEqual(len(g.bodies), 1)  # only the clip that has no receipt yet
        again = FakeGemini()
        run.stage_gemini(self.job, self.out, 1.0, 100, None, again)
        self.assertEqual(again.bodies, [])

    def test_m3_unknown_model_and_prices(self):
        with self.assertRaisesRegex(Block, "unknown model"):
            gem.listen([], None, "x", RANGES, self.tmp, 1, 1, None, model="gemini-9")
        self.assertEqual(gem.PRICES, {"gemini-3.1-flash-lite": (0.25, 0.75), "gemini-3.8-flash": (0.75, 3.75)})
        text = len(gem.prompt("E" + "0" * 16, "0" * 64).encode())
        tokens = int((32 * 10 + text / 2) * 1.15) + 1 + 500
        self.assertAlmostEqual(gem.worst_usd(gem.MODEL, 10), (tokens * 0.25 + 2048 * 0.75) / 1e6, places=8)

    def test_non_flex_answer_is_held(self):
        g = FakeGemini(tier="standard")
        self.run_job(gemini=g)
        self.assertEqual(len(g.bodies), 1)
        self.assertIn("HOLD", self.row(0)["Trạng thái"])

    def test_no_key_means_no_key_header(self):
        seen = []

        class Opener:
            def open(self, req, timeout):
                seen.append(req.headers)
                raise OSError

        with mock.patch.object(gem.urllib.request, "build_opener", return_value=Opener()):
            for key in (None, "k"):
                with self.assertRaises(OSError):
                    gem.http(gem.MODEL, {}, key)
        self.assertNotIn("X-goog-api-key", seen[0])
        self.assertEqual(seen[1]["X-goog-api-key"], "k")


class LaneTests(Base):
    def test_each_lane_first_match_wins(self):
        job = router.load_job(self.job)
        routed = router.route(job["rows"], job["scope"], job["texts"])
        self.assertEqual([r["lane"] for r in routed],
                         ["NGHE_TINYASR", "NGUOI_DUYET", "MAY_TU_SUA", "RA_CHU_GEMINI", "NGUOI_XEM", "GIU_RIENG", "NGHE_TINYASR"])
        self.assertIn("clean_drafts.py", routed[2]["next_step"])
        note = dict(job["rows"][1], before="[P003 note]")
        burmese = dict(job["rows"][1], before=SPAN1[0])
        self.assertEqual([r["lane"] for r in router.route([note, burmese], job["scope"], job["texts"])],
                         ["MAY_TU_SUA", "NGHE_TINYASR"])

    def test_vietnamese_table_and_unknown_header(self):
        row = ["P001", "CHƯA RÕ", "Cao", "EN", SPAN1[1], "", "", "mới"]
        job = router.load_job(make_job(self.tmp / "vi", [row], router.VI_HEADER))
        self.assertEqual(router.route(job["rows"], job["scope"], job["texts"])[0]["lane"], "NGHE_TINYASR")
        with self.assertRaisesRegex(Block, "header"):
            router.load_job(make_job(self.tmp / "h", [["a"]], ["x"]))

    def test_evidence_six_longest_and_present_in_raw(self):
        row = {"before": " ".join(SPAN1[:8]), "reason": "ကက ဟဟဟဟဟဟဟ"}
        found = router.evidence(row, RAW1)
        self.assertEqual(found, sorted(found, key=len, reverse=True))
        self.assertTrue(all(w in RAW1 for w in found) and 1 <= len(found) <= 6)
        many = {"before": " x ".join(SPAN1[:8]), "reason": ""}
        self.assertEqual(len(router.evidence(many, RAW1)), 6)

    def test_waiting_without_audio_or_engine(self):
        job = make_job(self.tmp / "na", audio=False)
        self.run_job(job=job, out=self.tmp / "o1")
        self.assertIn("WAIT_AUDIO", self.row(0, self.tmp / "o1")["Trạng thái"])
        run.run_job(self.job, self.tmp / "o2")
        self.assertIn("CHO_TINYASR", self.row(0, self.tmp / "o2")["Trạng thái"])


class ListeningTests(unittest.TestCase):
    def test_locate_and_not_located(self):
        found = tiny.locate({"P001": RAW1, "P003": RAW3, "P004": "ကခဂ"}, ASR)["spans"]
        self.assertEqual((found["P001"]["start"], found["P001"]["end"]), (0, 30))
        self.assertEqual(found["P004"], "NOT_LOCATED")

    def test_locate_long_talk_quickly(self):
        words = words_of(10000)
        spans = {f"P{i:03d}": " ".join(words[i * 100:(i + 1) * 100]) for i in range(100)}
        asr = [{"text": w, "start": i, "end": i + 1} for i, w in enumerate(words)]
        found = tiny.locate(spans, asr)["spans"]
        self.assertTrue(all(v != "NOT_LOCATED" for v in found.values()))

    def test_match_threshold_statuses_and_comparison(self):
        self.assertAlmostEqual(tiny.distance("abcd", "abce"), 0.25)
        raw = SPAN1[0] + SPAN1[1]
        self.assertEqual(gem.compare(raw, raw, "x"), "NGUON_CO_VE_DUNG")
        self.assertEqual(gem.compare(SPAN3[0], raw, SPAN3[0]), "NGUON_CO_VE_SAI")
        self.assertEqual(gem.compare("", raw, ""), "BA_BAN_KHAC_NHAU")
        located = tiny.locate({"P001": RAW1}, ASR)
        pcm = [b"\0" * 4 * 16000 * 35]
        for words, status in (([], "KHONG_RA_CHU"), (["ဟဟဟ"], "LECH"), (SPAN1[2:18], "KHOP")):
            clip = tiny.hear(2, 18, "P001", located, [[0, 35]], pcm, FakeASR(words) if words else lambda p, open_vad: [])
            self.assertEqual(clip["status"], status)

    def test_clips_are_merged_capped_and_at_most_three(self):
        located = tiny.locate({"P001": RAW1}, ASR)
        span, layout = located["spans"]["P001"], located["layout"]["P001"]
        clips = tiny.plan_clips([SPAN1[3], SPAN1[4], SPAN1[27]], span, layout, tiny.own_anchors(located, "P001"), [[0, 35]])
        self.assertEqual(len(clips), 2)
        self.assertTrue(all(b - a <= 30 for a, b in clips))


class TimelineTests(Base):
    def segments(self):
        return {s["span"]: s for s in json.loads((self.out / "moc_thoi_gian.json").read_text(encoding="utf-8"))["segments"]}

    def test_times_are_on_the_original_audio_and_parse_in_the_pipeline(self):
        self.run_job()
        seg = self.segments()
        self.assertEqual((seg["P003"]["startSec"], seg["P003"]["endSec"], seg["P003"]["method"]), (60.0, 90.0, "NEO_CHU"))
        self.assertEqual(seg["P003"]["originalTimestamp"], "01:00")
        self.assertEqual(len(seg["P001"]["sentences"]), 2)
        for s in (seg["P001"], seg["P003"]):
            self.assertEqual(parse_timestamp_to_seconds(s["originalTimestamp"]), int(s["startSec"]))
            self.assertEqual(parse_timestamp_to_seconds(s["originalTimestamp"]), s["originalTimestampSec"])
        self.assertEqual(parse_timestamp_to_seconds(run.stamp(3725.9)), 3725)
        head = json.loads((self.out / "moc_thoi_gian.json").read_text(encoding="utf-8"))
        self.assertIs(head["human_verified"], False)
        self.assertTrue(head["audio_sha256"] and head["scope_sha256"] and head["created_utc"] and head["tool_versions"])
        self.assertEqual(list(read_csv(self.out / "moc_thoi_gian.csv")[0]), run.TIMES)

    def test_held_span_once_without_time_or_text(self):
        self.run_job()
        seg = self.segments()["P002"]
        self.assertEqual((seg["method"], seg["startSec"], seg["originalTimestamp"], seg["sentences"]), ("GIU_RIENG", None, None, []))
        self.assertEqual([r["Đoạn"] for r in read_csv(self.out / "moc_thoi_gian.csv")].count("P002"), 1)

    def test_not_located_has_no_time(self):
        self.run_job(job=make_job(self.tmp / "na", audio=False))
        self.assertEqual({(s["method"], s["startSec"]) for k, s in self.segments().items() if k != "P002"},
                         {("CHUA_DINH_VI", None)})

    def test_interpolated_and_never_outside_ranges(self):
        located = tiny.locate({"P001": RAW1}, ASR[8:22])  # no anchor near either end
        unit = tiny.timeline(located, [[5, 25]])["P001"]
        self.assertEqual(unit["method"], "NOI_SUY")
        for u in [unit, *unit["sentences"]]:
            self.assertTrue(5 <= u["startSec"] <= u["endSec"] <= 25)

    def test_time_going_backwards_is_dropped(self):
        located = tiny.locate({"P001": RAW1, "P003": RAW3}, ASR)
        off = located["layout"]["P003"]["offset"]
        located["anchors"] = [(x, t - 62 if x >= off else t) for x, t in located["anchors"]]
        result = tiny.timeline(located, [[0, 95]])
        self.assertEqual((result["P003"]["method"], result["P003"]["startSec"]), ("CHUA_DINH_VI", None))
        self.assertIsNotNone(result["P001"]["startSec"])

    def test_model_answers_never_change_times_and_receipts_log_them(self):
        self.run_job(gemini=FakeGemini(extra={"startSec": 1}))
        self.assertEqual(self.segments()["P001"]["startSec"], 0.0)
        receipts = [json.loads(p.read_text()) for p in (self.out / "receipts").glob("*.json")]
        for r in receipts:
            self.assertTrue(r["clip_end_sec"] > r["clip_start_sec"] and r["called_utc"].endswith("+00:00"))
        row = self.row(0)
        self.assertTrue(row["Nghe từ (phút:giây)"] and row["Gọi Gemini lúc (UTC)"])


class CompareTests(Base):
    def setUp(self):
        super().setUp()
        short = mock.patch.object(run, "FILLER", 6.0)  # the synthetic talk is only 100 s long
        short.start()
        self.addCleanup(short.stop)

    def test_end_to_end_same_clips_on_rerun_and_cap(self):
        g = FakeGemini(heard=SPAN3[0])
        self.run_job(gemini=g, compare=5, max_calls=0, max_usd=0.0)
        first = (self.out / "compare_clips.json").read_bytes()
        self.assertEqual(g.bodies, [])
        asr = FakeASR()
        self.run_job(asr, g, compare=5, max_calls=4)
        self.assertEqual((self.out / "compare_clips.json").read_bytes(), first)
        self.assertEqual(len(g.bodies), 4)
        self.assertEqual(asr.calls, [c for c in asr.calls if c[1]])  # first pass reused for the same scope
        rows = read_csv(self.out / "so_sanh.csv")
        self.assertEqual((len(rows), list(rows[0])), (5, run.COMPARE))
        self.assertTrue(any(r["Mã clip"].startswith("C") for r in rows))
        gaps = [float(r["Lệch TinyASR–Gemini"]) for r in rows if r["Lệch TinyASR–Gemini"]]
        self.assertEqual(gaps, sorted(gaps, reverse=True))
        self.assertEqual(sum(r["Ghi chú"] == "Cần người nghe" for r in rows), 4)
        summary = json.loads((self.out / "tom_tat.json").read_text())["compare"]
        self.assertAlmostEqual(summary["actual_usd_from_usage"], 4 * (1000 * 0.25 + 100 * 0.75) / 1e6)
        self.assertEqual((summary["invalid_answers"], summary["clips"]), (0, 5))
        self.assertIsNotNone(summary["median_seconds_per_clip"]["gemini"])
        for clip in json.loads(first)["clips"]:
            self.assertTrue(any(a <= clip["a"] < clip["b"] <= b for a, b in RANGES))
            self.assertIn(clip["span"], ("P001", "P003"))

    def test_early_stop(self):
        for i, (bad, sent) in enumerate(((2, 2), (1, 4))):
            g = FakeGemini(bad=bad)
            self.run_job(gemini=g, out=self.tmp / f"stop{i}", compare=5)
            self.assertEqual(len(g.bodies), sent, bad)
            self.assertEqual(len(list((self.tmp / f"stop{i}" / "receipts").glob("*.json"))), sent)


class FakeDrive:
    def __init__(self, job, zipped=b"", result=True):
        self.log, self.files = [], {"scope": (job / "scope.json").read_bytes()}
        scope = json.loads(self.files["scope"])
        pins = [*scope["files"].values(), {"path": "wave/packet.txt", "sha256": sha((job / "wave/packet.txt").read_bytes())}]
        for i, pin in enumerate(pins):
            pin["drive_id"] = f"f{i}"
            self.files[f"f{i}"] = (job / pin["path"]).read_bytes()
        names = ["errors", "manifest", "audio"]
        scope["files"] = dict(zip(names, pins[:3]), packets=[pins[3]])
        self.files["scope"] = json.dumps(scope).encode()
        self.names = {"9.999_scope.json": ["scope"], "9.999_ket_qua.zip": ["result"] if result else []}
        self.files["result"] = zipped

    def __call__(self, method, url, body=None, content_type="application/zip"):
        self.log.append((method, url))
        if method == "PATCH":
            self.files["result"] = body
            return b"{}"
        if method == "POST":
            self.names["9.999_ket_qua.zip"] = ["result"]
            return b'{"id": "result"}'
        if "?q=" in url:
            name = next(n for n in self.names if n in run.urllib.parse.unquote_plus(url))
            return json.dumps({"files": [{"id": i} for i in self.names[name]]}).encode()
        if "fields=parents" in url:
            return b'{"parents": ["dir"]}'
        return self.files[url.split("/")[-1].split("?")[0]]


class DriveTests(Base):
    def drive(self, fake, out, gemini, may_create=False):
        return run.run_drive("9.999", out, fake, may_create, engine=lambda: FakeASR(), max_usd=1, max_calls=9, gemini=gemini)

    def test_updates_only_and_receipts_survive_runs(self):
        fake, g = FakeDrive(self.job), FakeGemini()
        self.drive(fake, self.tmp / "d1", g)
        self.assertEqual({m for m, _ in fake.log}, {"GET", "PATCH"})
        names = zipfile.ZipFile(io.BytesIO(fake.files["result"])).namelist()
        self.assertTrue({"bang_viec.csv", "tom_tat.json", "moc_thoi_gian.json"} <= set(names))
        again = FakeGemini()
        self.drive(fake, self.tmp / "d2", again)
        self.assertEqual((len(g.bodies), again.bodies), (2, []))

    def test_missing_result_zip(self):
        fake = FakeDrive(self.job, result=False)
        with self.assertRaisesRegex(Block, "exactly one"):
            self.drive(fake, self.tmp / "d", FakeGemini())
        self.assertFalse((self.tmp / "d").exists())
        self.assertEqual({m for m, _ in fake.log}, {"GET"})
        self.drive(fake, self.tmp / "d", FakeGemini(), may_create=True)  # the user's own login only
        self.assertEqual([m for m, _ in fake.log if m == "POST"], ["POST"])

    def test_written_back_even_when_a_stage_fails(self):
        fake = FakeDrive(self.job)
        with mock.patch.object(run, "stage_report", side_effect=Block("boom")):
            with self.assertRaises(Block):
                self.drive(fake, self.tmp / "d", FakeGemini())
        self.assertTrue(any(n.startswith("receipts/") for n in zipfile.ZipFile(io.BytesIO(fake.files["result"])).namelist()))


class CliAndFilesTests(Base):
    def test_command_prints_counts_only(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(run.main(["--job", str(self.job), "--out", str(self.out)]), 0)
            self.assertEqual(run.main(["--job", str(self.job), "--out", str(self.out)]), 2)
            (self.job / "errors.csv").write_text("changed")
            self.assertEqual(run.main(["--job", str(self.job), "--out", str(self.tmp / "o2")]), 2)
        printed = out.getvalue() + err.getvalue()
        for secret in ("SECRET", "P001", "errors.csv", str(self.tmp), SPAN1[10]):
            self.assertNotIn(secret, printed)


# Fake Apps Script services around the real .gs file. aonTextKey_/aonTextSha_ stand in for the owner's project.
HARNESS = r"""
const fs = require("fs"), vm = require("vm"), crypto = require("crypto");
const [gs, mp3, plan, out] = process.argv.slice(2), p = JSON.parse(fs.readFileSync(plan));
const signed = b => Array.from(new Int8Array(b.buffer, b.byteOffset, b.length));
const audio = fs.readFileSync(mp3), log = [], ranges = [], submits = [], gemini = [], files = {}, batches = [];
let keyReads = 0, trashed = 0, pendingPolls = p.pending || 0;
for (const [n, t] of Object.entries(p.preexisting || {})) files[n] = Buffer.from(t);
const blob = b => ({ getBytes: () => signed(b), getDataAsString: () => b.toString("utf8") });
const handle = n => ({ getBlob: () => blob(files[n]), setContent: t => { files[n] = Buffer.from(t); }, setTrashed: () => { trashed++; } });
const iterate = a => ({ hasNext: () => a.length > 0, next: () => a.shift() });
const folder = { getFilesByName: n => iterate(files[n] ? [handle(n)] : []),
  createFile: (a, text) => { const n = typeof a === "string" ? a : a.name;
    files[n] = Buffer.from(typeof a === "string" ? text : Uint8Array.from(a.bytes, x => x & 255)); return handle(n); } };
const reply = (code, body) => ({ getResponseCode: () => code, getContent: () => body, getContentText: () => JSON.stringify(body) });
let triggers = [{ getHandlerFunction: () => "aonTextWave01PollUntilDone" }];
const answer = (item, n) => {
  const parts = item.request.contents[0].parts, text = parts[1].text, echo = JSON.parse(text.slice(text.lastIndexOf("\n") + 1));
  const wrong = p.gemini === "bad" || (p.gemini === "bad-one" && echo.error_id === "C001");
  const x = { error_id: wrong ? "wrong" : echo.error_id, clip_sha256: echo.clip_sha256, heard: "\u1000\u1001", unclear: false };
  const one = echo.error_id === "C001";
  if (one && p.gemini === "error-row") return { metadata: item.metadata, error: { code: 13 } };
  const body = one && p.gemini === "bad-json" ? "{not json \u1002" : JSON.stringify(x);
  const finish = one && p.gemini === "cut" ? "MAX_TOKENS" : "STOP";
  return { metadata: item.metadata, response: { candidates: [{ finishReason: finish,
    content: { parts: [{ text: "thinking", thought: true }, { text: body }] } }],
    usageMetadata: { promptTokenCount: 1000, candidatesTokenCount: 100 } } };
};
const api = (url, o) => {
  gemini.push({ url: url, header: o.headers["x-goog-api-key"] });
  const path = url.split("/v1beta/")[1];
  if (o.method === "post") {
    const batch = JSON.parse(o.payload).batch, items = batch.inputConfig.requests.requests;
    submits.push({ path: path, marker: batch.displayName, ids: items.map(i => i.metadata.key), bytes: o.payload.length,
      config: items[0].request.generationConfig, text: items[0].request.contents[0].parts[1].text });
    if (p.gemini === "403") return reply(403, {});
    const first = submits.length === 1;
    if (p.gemini === "lost" && first) throw Error("timeout");
    batches.push({ name: "batches/b" + batches.length, displayName: batch.displayName, items: items });
    if (p.gemini === "crash" && first) throw Error("timeout");
    return reply(200, { name: batches[batches.length - 1].name });
  }
  if (path.startsWith("batches?")) return reply(200, { operations: batches.map(b => ({ name: b.name, metadata: { displayName: b.displayName } })) });
  const found = batches.find(b => b.name === path);
  const state = pendingPolls-- > 0 ? "BATCH_STATE_RUNNING" : "BATCH_STATE_SUCCEEDED";
  return reply(200, { name: path, metadata: { displayName: found.displayName, state: state },
    response: { inlinedResponses: { inlinedResponses: found.items.map(answer) } } });
};
const ctx = {
  Logger: { log: m => log.push(String(m)) }, MimeType: { PLAIN_TEXT: "text/plain" },
  LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }) },
  ScriptApp: { getOAuthToken: () => "token", getProjectTriggers: () => triggers.slice(),
    deleteTrigger: t => { triggers = triggers.filter(x => x !== t); },
    newTrigger: name => ({ timeBased: () => ({ everyMinutes: m => ({ create: () => {
      triggers.push({ getHandlerFunction: () => name, minutes: m }); } }) }) }) },
  Utilities: { base64Encode: b => Buffer.from(Uint8Array.from(b, x => x & 255)).toString("base64"),
    newBlob: (data, type, name) => { const bytes = typeof data === "string" ? signed(Buffer.from(data)) : data;
      return { bytes, type, name, getBytes: () => bytes }; } },
  DriveApp: { getFileById: () => ({ getSize: () => audio.length, getMimeType: () => "audio/mpeg", getBlob: () => blob(audio) }),
    getFolderById: () => ({ getFoldersByName: () => iterate([folder]), createFolder: () => folder }) },
  UrlFetchApp: { fetch: (url, o) => {
    if (url.includes("generativelanguage")) return api(url, o);
    const [a, b] = o.headers.Range.slice(6).split("-").map(Number); ranges.push([a, b]);
    return p.rest === "refused" ? reply(403, []) : reply(206, signed(audio.subarray(a, b + 1))); } },
  aonTextKey_: () => { keyReads++; return "SECRET-KEY"; },
  aonTextSha_: b => crypto.createHash("sha256").update(Uint8Array.from(b, x => x & 255)).digest("hex"),
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(gs, "utf8"), ctx);
Object.assign(ctx.aonNgheCfg, { TALK: "9.999", AUDIO_BYTES: audio.length }, p.cfg);
Object.assign(ctx, p.globals);
for (const name of p.runs) { try { ctx[name](); } catch (e) { log.push("THREW " + e.message); } }
fs.writeFileSync(out, JSON.stringify({ log, ranges, submits, gemini, keyReads, trashed,
  triggers: triggers.map(t => t.getHandlerFunction()),
  files: Object.fromEntries(Object.entries(files).map(([n, b]) => [n, b.toString("base64")])) }));
"""
PRESS = ["aonNgheChay", "aonNgheTheoDoi", "aonNgheTheoDoi"]
FOREIGN = ["aonTextWave01PollUntilDone"]


@unittest.skipUnless(shutil.which("node") and shutil.which("ffmpeg"), "node or ffmpeg is missing: .gs tests skipped")
class AppsScriptTests(Base):
    STATE = "9.999_gemini_50_clip.json"

    def mp3(self, *quality):
        path = self.tmp / f"synthetic{len(quality)}{quality[-1]}.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=100", "-ac", "1",
                        "-ar", "16000", "-c:a", "libmp3lame", *quality, str(path)], check=True)
        return path

    def gs(self, runs=PRESS, path=None, cfg=None, part=100000, **plan):
        path = path or self.mp3("-b:a", "32k")
        plan = dict({"runs": list(runs), "gemini": "ok", "globals": {}}, **plan)
        plan["cfg"] = dict({"CLIP_SECONDS": 1}, **(cfg or {}))
        plan["globals"] = dict({"aonNghePartMax": part}, **plan["globals"])
        (self.tmp / "harness.js").write_text(HARNESS)
        (self.tmp / "plan.json").write_text(json.dumps(plan))
        subprocess.run(["node", str(self.tmp / "harness.js"), str(HERE / "AON_Nghe_50_Clip.gs"), str(path),
                        str(self.tmp / "plan.json"), str(self.tmp / "gs.json")], check=True)
        got = json.loads((self.tmp / "gs.json").read_text())
        got["files"] = {n: base64.b64decode(b) for n, b in got["files"].items()}
        got["state"] = json.loads(got["files"].get(self.STATE, b"null"))
        got["audio"], got["limit"] = path.read_bytes(), int(path.stat().st_size * 0.75)
        self.assertEqual(got["trashed"], 0)
        self.assertEqual([t for t in got["triggers"] if t != "aonNgheTheoDoi"], FOREIGN)
        return got

    def parts(self, got):
        return b"".join(got["files"][p["name"]] for p in got["state"]["parts"])

    def sent(self, got):
        return [i for s in got["submits"] for i in s["ids"]]

    def test_limit_frames_parts_and_two_batches(self):
        for rest in ("ok", "refused"):
            got = self.gs(rest=rest)
            self.assertTrue(all(0 <= a <= b < got["limit"] for a, b in got["ranges"]))
            joined = self.parts(got)
            self.assertEqual(joined, got["audio"][:len(joined)])
            self.assertTrue(got["limit"] - 400 < len(joined) <= got["limit"])
            self.assertGreater(len(got["state"]["parts"]), 2)
            for p in got["state"]["parts"]:
                self.assertEqual(p["sha256"], sha(joined[p["b0"]:p["b1"]]))
                self.assertLessEqual(p["b1"] - p["b0"], 100000)
            self.assertEqual([len(s["ids"]) for s in got["submits"]], [3, 47])
            self.assertEqual({s["path"] for s in got["submits"]}, {"models/gemini-3.1-flash-lite:batchGenerateContent"})
            self.assertEqual(got["triggers"], FOREIGN)
            clips = got["state"]["clips"]
            self.assertEqual(len(clips), 50)
            for c in clips:
                self.assertEqual((got["audio"][c["b0"]], got["audio"][c["b0"] + 1] & 0xE0), (0xFF, 0xE0))
                self.assertTrue(c["b1"] <= got["limit"] and 0.9 < c["t1"] - c["t0"] < 1.1 and not c["approx"])
                self.assertEqual((c["status"], c["sha256"]), ("COMPLETE", sha(got["audio"][c["b0"]:c["b1"]])))
                self.assertTrue(c["called_utc"] and c["usd"] == (1000 * 0.25 + 100 * 0.75) / 1e6)
            self.assertNotIn("_ID", json.dumps(got["state"]))

    def test_press_while_running_only_polls_with_one_trigger(self):
        got = self.gs(runs=["aonNgheChay"] * 3, pending=9)
        self.assertEqual((len(got["submits"]), got["triggers"]), (1, FOREIGN + ["aonNgheTheoDoi"]))
        got = self.gs(runs=["aonNgheChay", "aonNgheDung"])
        self.assertEqual((len(got["submits"]), got["triggers"]), (1, FOREIGN))

    def test_existing_files_are_never_replaced(self):
        name = "9.999_phan_1.mp3"
        got = self.gs(preexisting={name: "someone else's file"})
        self.assertEqual(got["files"][name], b"someone else's file")
        self.assertEqual(got["state"]["parts"][0]["name"], "9.999_phan_1_b2.mp3")
        self.assertEqual(self.parts(got), got["audio"][:len(self.parts(got))])

    def test_vbr_marks_times_as_approximate(self):
        got = self.gs(path=self.mp3("-q:a", "6"))
        self.assertTrue(got["state"]["vbr"] and all(c["approx"] for c in got["state"]["clips"]))

    def test_preview_is_free_and_key_never_stored(self):
        got = self.gs(runs=["aonNgheXemTruoc"])
        self.assertEqual((got["gemini"], got["keyReads"], got["files"], got["triggers"]), ([], 0, {}, FOREIGN))
        self.assertIn("50", got["log"][0])
        got = self.gs()
        self.assertTrue(all(r["header"] == "SECRET-KEY" and "SECRET" not in r["url"] for r in got["gemini"]))
        self.assertNotIn("SECRET", json.dumps(got["log"]) + json.dumps(got["state"]))
        self.assertNotIn("\u1000", json.dumps(got["log"], ensure_ascii=False))

    def test_cost_cap_lowers_output_or_sends_nothing(self):
        got = self.gs(cfg={"MAX_USD": 0.06})
        self.assertEqual({s["config"]["maxOutputTokens"] for s in got["submits"]}, {1024})
        self.assertTrue(any("1024" in line for line in got["log"]))
        self.assertLessEqual(sum(c["reserved_usd"] for c in got["state"]["clips"]), 0.06)
        got = self.gs(cfg={"MAX_USD": 0.01})
        self.assertEqual((got["submits"], got["triggers"]), ([], FOREIGN))

    def test_canary_and_http_refusal(self):
        got = self.gs(gemini="bad")
        self.assertEqual((len(got["submits"]), got["triggers"]), (1, FOREIGN))
        self.assertEqual(len(self.gs(gemini="bad-one")["submits"]), 2)
        got = self.gs(gemini="403")
        self.assertEqual((len(got["submits"]), got["state"]["clips"][0]["status"], got["triggers"]), (1, "HOLD", FOREIGN))

    def test_invalid_answers_keep_what_was_paid_for(self):
        cases = (("bad-one", "ECHO_SAI", "STOP"), ("bad-json", "JSON_HONG", "STOP"),
                 ("cut", "CHUA_TRON", "MAX_TOKENS"), ("error-row", "LOI_MAY_CHU", ""))
        for mode, code, finish in cases:
            got = self.gs(gemini=mode)
            clip = got["state"]["clips"][0]
            self.assertEqual((clip["status"], clip["hold_reason"], clip["finish_reason"]), ("HOLD", code, finish), mode)
            self.assertNotIn("heard", clip)
            self.assertNotIn("thinking", clip["raw_text"])
            self.assertEqual(bool(clip["raw_text"]), mode != "error-row")
            if mode == "bad-json":
                self.assertEqual(clip["raw_text"], "{not json \u1002")
            self.assertTrue(any(f"{code} 1" in line for line in got["log"]), mode)
            self.assertNotIn("\u1002", json.dumps(got["log"], ensure_ascii=False))
            self.assertNotIn("not json", json.dumps(got["log"]))

    def test_no_batch_is_submitted_twice_after_a_crash(self):
        got = self.gs(gemini="crash", runs=PRESS + ["aonNgheChay"])
        self.assertEqual((len(self.sent(got)), len(set(self.sent(got)))), (50, 50))
        self.assertEqual({c["status"] for c in got["state"]["clips"]}, {"COMPLETE"})
        got = self.gs(gemini="lost", runs=PRESS + ["aonNgheChay"])  # never reached the server
        self.assertEqual((len(got["submits"]), got["state"]["batches"][0]["status"]), (1, "STARTED"))

    def test_large_payload_splits_and_slow_preparation_resumes(self):
        got = self.gs(runs=["aonNgheChay"] + ["aonNgheTheoDoi"] * 20, globals={"aonNghePayloadMax": 100000})
        self.assertGreater(len(got["submits"]), 2)
        self.assertTrue(all(s["bytes"] <= 100000 + 500 for s in got["submits"]))
        self.assertEqual((len(self.sent(got)), len(set(self.sent(got)))), (50, 50))
        got = self.gs(runs=["aonNgheChay"] + ["aonNgheTheoDoi"] * 9, globals={"aonNgheTimeMs": -1})
        self.assertIn("chuẩn bị", got["log"][0])
        self.assertEqual(self.parts(got), got["audio"][:len(self.parts(got))])
        self.assertEqual([len(s["ids"]) for s in got["submits"]], [3, 47])

    def test_compare_from_uses_the_same_bytes_without_gemini(self):
        got = self.gs()
        job = make_job(self.tmp / "gsjob", audio=False, allowed_audio_ranges=[[0, 35], [58, 73]])
        (job / "talk.mp3").write_bytes(self.parts(got))
        scope = json.loads((job / "scope.json").read_text())
        scope["files"]["audio"] = {"path": "talk.mp3", "sha256": sha(self.parts(got))}
        (job / "scope.json").write_text(json.dumps(scope))
        result = self.tmp / "result.json"
        result.write_bytes(got["files"][self.STATE])

        def asr(pcm, open_vad=False):
            if open_vad:
                return [{"text": SPAN1[0], "start": 0, "end": 1}]
            first = len(pcm) / 4 / 16000 > 30
            return [dict(w, start=w["start"] - (0 if first else 58), end=w["end"] - (0 if first else 58))
                    for w in ASR if (w["start"] < 40) == first and (first or w["end"] <= 73)]

        g = FakeGemini()
        run.run_job(job, self.out, engine=lambda: asr, call=g, compare_from=result)
        self.assertEqual(g.bodies, [])
        rows = read_csv(self.out / "so_sanh.csv")
        summary = json.loads((self.out / "tom_tat.json").read_text())["compare"]
        self.assertEqual(len(rows) + summary["clips_outside_scope"], 50)
        self.assertGreater(summary["clips_outside_scope"], 0)
        self.assertTrue(all(r["Gemini nghe"] == "\u1000\u1001" for r in rows))
        self.assertTrue((self.out / "moc_thoi_gian.json").is_file())
        result.write_bytes(got["files"][self.STATE].replace(b'"sha256":"', b'"sha256":"0', 1))
        with self.assertRaisesRegex(Block, "joined parts"):
            run.run_job(job, self.tmp / "o2", engine=lambda: asr, compare_from=result)

class WorkflowTests(unittest.TestCase):
    TEXT = (HERE.parents[2] / ".github/workflows/aon-error-job.yml").read_text(encoding="utf-8")

    def test_public_repository_rules(self):
        smoke, job = self.TEXT.split("\n  run:\n")
        self.assertNotIn("upload-artifact", self.TEXT)
        self.assertNotIn("secrets.", smoke)
        for needed in ("permissions:\n  contents: read", "cancel-in-progress: false"):
            self.assertIn(needed, self.TEXT)
        self.assertEqual(self.TEXT.count("persist-credentials: false"), self.TEXT.count("actions/checkout@"))
        self.assertIn("if: github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'", job)
        self.assertIn("needs: smoke", job)
        self.assertIn("actions/cache/restore@", job)  # the private job never saves a cache
        self.assertNotIn("actions/cache@", job)
        self.assertIn("inputs.max_usd != '0' && secrets.GEMINI_API_KEY", job)
        self.assertIn('--out "$RUNNER_TEMP/', job)
        for line in self.TEXT.splitlines():  # inputs reach scripts through env only
            if "inputs." in line and not line.lstrip().startswith(("if:", "run-name:")):
                self.assertRegex(line, r"^ +[A-Z_]+: \$\{\{ inputs\.")

    @unittest.skipUnless(shutil.which("bash") and shutil.which("awk"), "bash or awk is missing")
    def test_input_check_rejects_bad_values(self):
        block = self.TEXT.split("- name: Check the inputs")[1].split("        run: |\n")[1].split("      - uses:")[0]
        script = "\n".join(line[10:] for line in block.splitlines())

        def code(talk="9.999", usd="0", calls="0"):
            env = dict(os.environ, TALK=talk, MAX_USD=usd, MAX_CALLS=calls)
            return subprocess.run(["bash", "-c", script], env=env, capture_output=True).returncode

        self.assertEqual((code(), code(usd="0.25", calls="50"), code(usd="5")), (0, 0, 0))
        for bad in ({"talk": "9.99"}, {"talk": "9.999; id"}, {"usd": "6"}, {"usd": "-1"}, {"usd": "1e3"}, {"calls": "x"}):
            self.assertNotEqual(code(**bad), 0, bad)


if __name__ == "__main__":
    unittest.main()
