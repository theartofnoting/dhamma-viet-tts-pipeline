import json
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import aon_batch_canary as q

def good():
    return {"metadata": {"state": "JOB_STATE_SUCCEEDED"}, "response": {"output": {
        "inlinedResponses": {"inlinedResponses": [{"metadata": {"key": q.REQUEST_KEY}, "response": {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps({
                "findings": [{"id": "P001", "type": "NUMBER"}, {"id": "P002", "type": "POLARITY"}]})}]}}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 40, "thoughtsTokenCount": 25}
        }}]}}}}

class BatchCanaryTests(unittest.TestCase):
    def setUp(self):
        # Do not mix mocked receipts with the actual provider receipt in CI logs.
        quiet = patch('sys.stdout', io.StringIO())
        quiet.start()
        self.addCleanup(quiet.stop)

    def test_rest_state_and_real_response_shape(self):
        x = good()
        x['metadata']['state'] = 'BATCH_STATE_SUCCEEDED'
        self.assertEqual(q.batch_state(x), 'JOB_STATE_SUCCEEDED')
        self.assertEqual(q.validate_result(x)['prompt_tokens'], 100)
        self.assertEqual(q.batch_state({'metadata': {'state': 'BATCH_STATE_PENDING'}}), 'JOB_STATE_PENDING')
        self.assertEqual(q.batch_state({'state': 'BATCH_STATE_RUNNING'}), 'JOB_STATE_RUNNING')

    def test_exactly_one_batch_request_and_no_flex_fallback(self):
        _, body = q.payload()
        items = body["batch"]["inputConfig"]["requests"]["requests"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["metadata"]["key"], q.REQUEST_KEY)
        self.assertNotIn("serviceTier", items[0]["request"])
        self.assertEqual(items[0]["request"]["generationConfig"]["maxOutputTokens"], q.MAX_OUTPUT)
        self.assertLess(q.cost_reservation(1000), q.MAX_USD)

    def test_bad_token_count_blocks(self):
        for v in [None, 0, True, 1001]:
            with self.assertRaises(q.Block):
                q.cost_reservation(v)

    def test_valid_result_and_usage(self):
        r = q.validate_result(good())
        self.assertEqual(r["thinking_tokens"], 25)
        self.assertLess(r["estimated_batch_usd"], q.MAX_USD)
        self.assertFalse(r["billing_dashboard_verified"])

    def test_wrong_semantics_blocks(self):
        x = good()
        x["response"]["output"]["inlinedResponses"]["inlinedResponses"][0]["response"]["candidates"][0]["content"]["parts"][0]["text"] = '{"findings":[]}'
        with self.assertRaises(q.Block):
            q.validate_result(x)

    def test_duplicate_results_block(self):
        x = good()
        v = x["response"]["output"]["inlinedResponses"]["inlinedResponses"]
        v.append(v[0])
        with self.assertRaises(q.Block):
            q.validate_result(x)

    def test_poll_only_never_submits(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"GEMINI_API_KEY": "synthetic"}), patch.object(q, "find_existing", return_value=None), patch.object(q, "request", side_effect=AssertionError("unexpected call")):
            self.assertEqual(q.run(Path(tmp), False, 0), 2)

    def test_submit_uncertain_never_retries(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"GEMINI_API_KEY": "synthetic"}), patch.object(q, "find_existing", return_value=None), patch.object(q, "request", side_effect=[{"totalTokens": 100}, q.Block("uncertain")]) as r:
            self.assertEqual(q.run(Path(tmp), True, 0), 2)
            self.assertEqual(r.call_count, 2)
            self.assertEqual(r.call_args.args[0], "models/" + q.MODEL + ":batchGenerateContent")

    def test_existing_never_submits(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"GEMINI_API_KEY": "synthetic"}), patch.object(q, "find_existing", return_value={"name": "batches/test"}), patch.object(q, "request", return_value=good()) as r:
            self.assertEqual(q.run(Path(tmp), True, 0), 0)
            r.assert_called_once_with("batches/test", "synthetic")

if __name__ == "__main__":
    unittest.main()
