import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import aon_batch_text_review as q
from compile_text_batch_waves import compile_waves
import prepare_retry_queue as retry
import run_text_batch_waves as runner

TRUNCATED = {"P001", "P002", "P003", "P004", "P005"}


def reply(key, text, finish="STOP"):
    return {"metadata": {"key": key}, "response": {
        "candidates": [{"finishReason": finish, "content": {"parts": [{"text": text}]}}],
        "usageMetadata": {"promptTokenCount": 100 * int(key[-1]), "candidatesTokenCount": 50, "thoughtsTokenCount": 10}}}


def good(key):
    talk, span = key.split(":")
    return reply(key, json.dumps({"talk_id": talk, "span_id": span, "decision": "PASS_TEXT_ONLY", "audio_status": "NOT_CERTIFIED",
                                  "checks": {c: "PASS" for c in q.CHECKS}, "issues": [], "notes": ""}))


class FakeProvider:
    """Stands in for the network. Spans in `truncate` stop at MAX_TOKENS."""
    def __init__(self):
        self.jobs = {}
        self.truncate = set()

    def request(self, path, key, body=None):
        if path.endswith(":countTokens"):
            return {"totalTokens": 100}
        if path.endswith(":batchGenerateContent"):
            name = f"batches/job{len(self.jobs) + 1}"
            keys = [r["metadata"]["key"] for r in body["batch"]["inputConfig"]["requests"]["requests"]]
            items = [reply(k, '{"talk_id":', "MAX_TOKENS") if k.split(":")[1] in self.truncate else good(k) for k in keys]
            self.jobs[name] = {"name": name, "metadata": {"state": "BATCH_STATE_SUCCEEDED", "displayName": body["batch"]["displayName"]},
                               "response": {"inlinedResponses": {"inlinedResponses": items}}}
            return self.jobs[name]
        return self.jobs[path]

    def find(self, key, marker):
        return next((j for j in self.jobs.values() if j["metadata"]["displayName"] == marker), None)


class RetryQueue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d = Path(temp.name)
        self.refs = self.d / "refs"
        self.refs.mkdir()
        (self.refs / "burmese_common_errors.tsv").write_text("misheard\tcandidate\nTEST\ttest\n")
        (self.refs / "pali_to_en.tsv").write_text("pali\ten\ntest\ttest\n")
        (self.refs / "pali_to_vi.tsv").write_text("pali\tvi\ntest\ttest\n")
        self.provider = FakeProvider()
        network = patch.multiple(q, request=self.provider.request, find_existing=self.provider.find)
        network.start()
        self.addCleanup(network.stop)
        env = patch.dict(os.environ, {"GEMINI_API_KEY": "synthetic"})
        env.start()
        self.addCleanup(env.stop)
        self.printed = io.StringIO()
        for redirect in (contextlib.redirect_stdout(self.printed), contextlib.redirect_stderr(self.printed)):
            redirect.__enter__()
            self.addCleanup(redirect.__exit__, None, None, None)
        first = self.manifest("first", ["P001", "P002", "P003", "P004", "P005", "P006"])
        second = self.manifest("second", ["P007", "P008"])
        q.write_json(self.d / "queue.json", {"waves": [first, second]})
        self.provider.truncate = TRUNCATED
        self.run_queue(self.d / "queue.json", self.d / "old", 2048)
        self.provider.truncate = set()
        self.origin = self.d / "old" / "wave_001"
        self.new = self.d / "retry"

    def manifest(self, name, spans):
        # Blank lines and CRLF inside the text must survive being repacked.
        packet = self.d / f"{name}.txt"
        packet.write_bytes("".join(f"== {s} {lang} ==\nLine {s} {lang}\r\n\r\n  second paragraph\n\n"
                                   for s in spans for lang in ("RAW", "EN", "VI")).encode())
        path = self.d / f"{name}.json"
        q.write_json(path, {"talk_id": "9.999", "allow_text_review": True, "review_mode": "TRILANGUAGE", "allowed_spans": spans,
                            "held_spans": ["P099"], "packets": [{"path": packet.name, "sha256": q.sha(packet.read_bytes())}]})
        return {"manifest": path.name, "sha256": q.sha(path.read_bytes())}

    def run_queue(self, queue, out, cap=4096, **approval):
        return runner.run(SimpleNamespace(queue=queue, out=out, reference_dir=self.refs, approve_batch=True, max_usd_total=1.0,
                                          max_usd_per_wave=.5, max_total_tokens=500000, max_requests_per_wave=12,
                                          max_output_tokens=cap, thinking_level="MEDIUM", poll_seconds=0, **approval))

    def prepare(self, **changes):
        args = dict(run=self.origin, out=self.new, reference_dir=self.refs, pilot=None, then_queue=None,
                    thinking_level="MEDIUM", max_output_tokens=4096)
        return retry.prepare(SimpleNamespace(**{**args, **changes}))

    def approve(self):
        """An independent reviewer's receipt for the wave that is waiting."""
        status = q.read_json(self.new / "run" / "queue_status.json")
        path = self.d / "receipt.json"
        q.write_json(path, {"decision": "APPROVE_NEXT_WAVE", "reviewed_summary_sha256": status["required_reviewed_summary_sha256"],
                            "reviewed_plan_sha256": status["required_reviewed_plan_sha256"],
                            "next_wave_plan_sha256": status["next_wave_plan_sha256"], "quality_checked": True, "cost_checked": True,
                            "reviewer": "synthetic", "notes": "synthetic"})
        return dict(approve_next_wave=status["required_reviewed_summary_sha256"], quality_receipt=path,
                    quality_receipt_sha256=q.sha(path.read_bytes()))

    def spans(self, name):
        return q.read_json(self.new / name)["allowed_spans"]

    def test_pilot_first_and_nothing_sent(self):
        jobs = len(self.provider.jobs)
        self.prepare(then_queue=self.d / "queue.json")
        self.assertEqual(len(self.provider.jobs), jobs)
        # Longest, middle, shortest prompt; the good P006 is never paid for twice.
        self.assertEqual(self.spans("pilot_manifest.json"), ["P001", "P003", "P005"])
        self.assertEqual(self.spans("rest_manifest.json"), ["P002", "P004"])
        self.assertEqual(self.spans("later_001/manifest.json"), ["P007", "P008"])
        self.assertEqual(q.read_json(self.new / "pilot_manifest.json")["held_spans"], ["P099"])

    def test_full_cycle_stops_after_pilot_then_merges(self):
        self.prepare(then_queue=self.d / "queue.json")
        queue, out = self.new / "queue.json", self.new / "run"
        self.assertEqual(self.run_queue(queue, out), 0)
        self.assertEqual(len(self.provider.jobs), 2)  # the failed wave and the pilot
        self.assertEqual(q.read_json(out / "queue_status.json")["status"], "WAIT_INDEPENDENT_QUALITY_COST_APPROVAL_NOT_RELEASE")
        self.assertEqual(self.run_queue(queue, out), 0)
        self.assertEqual(len(self.provider.jobs), 2)  # repeating the command sends nothing

        retry.merge(SimpleNamespace(dir=self.new))
        partial = q.read_json(self.new / "merged" / "combined_summary.json")
        self.assertEqual(partial["model_status_counts"], {"HOLD_INVALID_MODEL_RESPONSE": 2, "PASS_TEXT_ONLY": 4})

        self.run_queue(queue, out, **self.approve())
        self.assertEqual(len(self.provider.jobs), 3)
        self.run_queue(queue, out, **self.approve())
        self.assertEqual(len(self.provider.jobs), 4)
        retry.merge(SimpleNamespace(dir=self.new))
        total = q.read_json(self.new / "merged" / "combined_summary.json")
        self.assertEqual(total["model_status_counts"], {"PASS_TEXT_ONLY": 8})
        self.assertEqual((total["spans"], total["responses"], total["usage_unknown"]), (8, 13, 0))
        self.assertEqual({r["span_id"] for r in total["superseded_invalid_responses"]}, TRUNCATED)
        # Money spent on the cut-off replies still counts.
        self.assertEqual(total["thinking_tokens"], 13 * 10)

    def test_pilot_truncated_again_stops_queue(self):
        self.prepare()
        self.provider.truncate = {"P003"}
        self.assertEqual(self.run_queue(self.new / "queue.json", self.new / "run"), 2)
        self.assertEqual(len(self.provider.jobs), 2)

    def test_same_or_tighter_settings_blocked(self):
        for changes in ({"max_output_tokens": 2048}, {"max_output_tokens": 1536, "thinking_level": "LOW"}):
            with self.assertRaises(q.Block):
                self.prepare(**changes)
        self.assertFalse(self.new.exists())
        self.assertEqual(self.prepare(max_output_tokens=2048, thinking_level="LOW"), 0)

    def test_pilot_choice_is_limited(self):
        for pilot in (["P006"], ["P099"], ["P001", "P001"], ["P001", "P002", "P003", "P004"]):
            with self.assertRaises(q.Block):
                self.prepare(pilot=pilot)
        self.prepare(pilot=["P004", "P002"])
        self.assertEqual(self.spans("pilot_manifest.json"), ["P002", "P004"])

    def test_failed_prepare_leaves_no_folder(self):
        with self.assertRaises(q.Block):
            self.prepare(max_output_tokens=9999)
        self.assertFalse(self.new.exists())

    def combined(self, repairs):
        self.prepare()
        self.run_queue(self.new / "queue.json", self.new / "run")
        retry.merge(SimpleNamespace(dir=self.new))
        path = self.new / "merged_waves.json"
        manifest = q.read_json(path)
        if repairs is None:
            del manifest["waves"][1]["repairs_plan_sha256"]
        else:
            manifest["waves"][1]["repairs_plan_sha256"] = repairs
        q.write_json(path, manifest)
        return path

    def test_repeat_without_declared_repair_blocked(self):
        with self.assertRaisesRegex(q.Block, "duplicate"):
            compile_waves(self.combined(None), self.new / "again")

    def test_repair_of_unknown_wave_blocked(self):
        with self.assertRaisesRegex(q.Block, "must follow"):
            compile_waves(self.combined("e" * 64), self.new / "again")

    def test_valid_answer_cannot_be_replaced(self):
        # Running P006 again and calling it a repair would swap a result the owner already has.
        q.write_json(self.d / "q2.json", {"waves": [self.manifest("again", ["P006"])]})
        self.run_queue(self.d / "q2.json", self.d / "two")
        waves = []
        for name in ("old/wave_001", "two/wave_001"):
            summary = self.d / name / "summary.json"
            waves.append({"path": name, "plan_sha256": q.read_json(summary)["plan_sha256"], "summary_sha256": q.sha(summary.read_bytes())})
        waves[1]["repairs_plan_sha256"] = waves[0]["plan_sha256"]
        q.write_json(self.d / "swap.json", {"waves": waves})
        with self.assertRaisesRegex(q.Block, "only replace an invalid"):
            compile_waves(self.d / "swap.json", self.d / "swap")

    def test_changed_source_cannot_replace(self):
        path = self.d / "first.txt"
        path.write_bytes(path.read_bytes().replace(b"Line P001 VI", b"Edited P001 VI"))
        manifest = q.read_json(self.d / "first.json")
        manifest["packets"][0]["sha256"] = q.sha(path.read_bytes())
        manifest_path = self.d / "first.json"
        q.write_json(manifest_path, manifest)
        q.write_json(self.d / "q3.json", {"waves": [{"manifest": "first.json", "sha256": q.sha(manifest_path.read_bytes())}]})
        self.run_queue(self.d / "q3.json", self.d / "three")
        waves = []
        for name in ("old/wave_001", "three/wave_001"):
            summary = self.d / name / "summary.json"
            waves.append({"path": name, "plan_sha256": q.read_json(summary)["plan_sha256"], "summary_sha256": q.sha(summary.read_bytes())})
        waves[1]["repairs_plan_sha256"] = waves[0]["plan_sha256"]
        q.write_json(self.d / "drift.json", {"waves": waves})
        with self.assertRaisesRegex(q.Block, "source text differs"):
            compile_waves(self.d / "drift.json", self.d / "drift")


if __name__ == "__main__":
    unittest.main()
