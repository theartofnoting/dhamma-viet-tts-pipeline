import json,tempfile,unittest
from pathlib import Path
import run_text_batch_waves as w
from aon_batch_text_review import Block,sha
class TestWaveDriver(unittest.TestCase):
    def test_manifest_pins_and_duplicate(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/'m.json';p.write_text('{}')
            q=root/'queue.json';entry={"manifest":p.name,"sha256":sha(p.read_bytes())}
            q.write_text(json.dumps({"waves":[entry]}))
            self.assertEqual(w.wave_specs(q),[p])
            q.write_text(json.dumps({"waves":[entry,entry]}))
            with self.assertRaises(Block):w.wave_specs(q)
    def test_reject_bad_pin(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'m.json').write_text('{}')
            q=root/'q.json';q.write_text(json.dumps({"waves":[{"manifest":"m.json","sha256":"0"*64}]}))
            with self.assertRaises(Block):w.wave_specs(q)
    def test_unknown_usage_stops_wave(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'summary.json').write_text(json.dumps({"status":"MODEL_SCREEN_COMPLETE_NOT_RELEASE","audio_status":"NOT_CERTIFIED","requests":1,"usage_known":0,"estimated_batch_usd":None}))
            with self.assertRaises(Block):w.summarize_usage(root)
    def test_invalid_model_result_stops_wave(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'summary.json').write_text(json.dumps({"status":"MODEL_SCREEN_COMPLETE_NOT_RELEASE","audio_status":"NOT_CERTIFIED","requests":1,"usage_known":1,"estimated_batch_usd":0.01,"model_status_counts":{"HOLD_INVALID_MODEL_RESPONSE":1}}))
            with self.assertRaises(Block):w.summarize_usage(root)
if __name__=="__main__":unittest.main()
