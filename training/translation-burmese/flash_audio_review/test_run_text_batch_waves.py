import json,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import run_text_batch_waves as w
from aon_batch_text_review import Block,sha,write_json,read_json,private_csv
from compile_text_batch_waves import PRIOR_FIELDS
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
    def test_invalid_model_result_accounts_then_stops_next_wave(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);out=root/"out";first=out/"wave_001";first.mkdir(parents=True)
            info={"plan_sha256":"1"*64,"model_status_counts":{"HOLD_INVALID_MODEL_RESPONSE":1},
                  "provider_finish_reason_counts":{"MAX_TOKENS":1}}
            write_json(first/"summary.json",info)
            a=SimpleNamespace(out=out,approve_batch=True,max_usd_total=1.0,max_usd_per_wave=.2,
                max_total_tokens=10000,max_requests_per_wave=1,max_output_tokens=512,poll_seconds=0,
                reference_dir=root,queue=root/"queue")
            ps=[root/"m1",root/"m2"]
            plans=[{"inputs":{"9.999:P00"+str(i):{}},"requests":1,"plan_sha256":str(i)*64} for i in (1,2)]
            def save(t,p,b):t.mkdir(parents=True,exist_ok=True)
            with patch.object(w,"queue_data",return_value=(ps,None)),patch.object(w,"build_plan",side_effect=[(p,{},None) for p in plans]),patch.object(w,"save_plan",side_effect=save),patch.object(w,"submit") as submit,patch.object(w,"poll") as poll,patch.object(w,"summarize_usage",return_value=(60,.01,info)),patch("compile_text_batch_waves.compile_waves"):
                self.assertEqual(w.run(a),2)
                submit.assert_not_called();poll.assert_not_called()
            status=read_json(out/"queue_status.json")
            self.assertEqual(status["status"],"QUALITY_HOLD_INVALID_MODEL_RESPONSE_NO_NEXT_WAVE")
            self.assertEqual(status["estimated_completed_usd"],.01)
            self.assertEqual(status["tokens_completed"],60)
            self.assertEqual(status["invalid_model_responses"],1)

    def queue_with_prior(self,root):
        p=root/"m.json";p.write_text("{}")
        q=root/"queue.json";entry={"manifest":p.name,"sha256":sha(p.read_bytes())}
        prior=root/"prior.csv";private_csv(prior,PRIOR_FIELDS,[])
        spec={"path":prior.name,"sha256":sha(prior.read_bytes())}
        data={"waves":[entry],"prior_accepted":spec}
        write_json(q,data)
        return q,prior,data
    def test_prior_copy_and_pin(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);q,prior,data=self.queue_with_prior(root)
            specs,pin=w.queue_data(q)
            out=root/"out";out.mkdir()
            dest=w.completed_manifest(out,[],pin)
            spec=read_json(dest)["prior_accepted"]
            self.assertEqual(spec["sha256"],sha(prior.read_bytes()))
            self.assertEqual((out/spec["path"]).read_bytes(),prior.read_bytes())
            with self.assertRaises(Block):w.completed_manifest(out,[],None)
    def test_prior_without_pin_block(self):
        with tempfile.TemporaryDirectory() as td:
            q,p,data=self.queue_with_prior(Path(td))
            del data["prior_accepted"]["sha256"];write_json(q,data)
            with self.assertRaises(Block):w.queue_data(q)
    def test_prior_mismatch_block(self):
        with tempfile.TemporaryDirectory() as td:
            q,p,data=self.queue_with_prior(Path(td))
            p.write_text("changed")
            with self.assertRaises(Block):w.queue_data(q)
    def test_quality_receipt_gate_and_mutations(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);target=root/"wave";target.mkdir()
            prev={"summary_sha256":"a"*64,"plan_sha256":"b"*64}
            nxt={"plan_sha256":"c"*64}
            self.assertFalse(w.approve_next(SimpleNamespace(),prev,nxt,target))
            raw={"decision":"APPROVE_NEXT_WAVE","reviewed_summary_sha256":"a"*64,"reviewed_plan_sha256":"b"*64,
                 "next_wave_plan_sha256":"c"*64,"quality_checked":True,"cost_checked":True,"reviewer":"synthetic","notes":"reviewed"}
            r=root/"receipt.json";write_json(r,raw)
            def args():
                return SimpleNamespace(approve_next_wave="a"*64,quality_receipt=r,quality_receipt_sha256=sha(r.read_bytes()))
            a=args();a.quality_receipt_sha256="0"*64
            with self.assertRaises(Block):w.approve_next(a,prev,nxt,target)
            a=args();a.approve_next_wave="0"*64
            with self.assertRaises(Block):w.approve_next(a,prev,nxt,target)
            raw["cost_checked"]=False;write_json(r,raw)
            with self.assertRaises(Block):w.approve_next(args(),prev,nxt,target)
            raw["cost_checked"]=True;raw["next_wave_plan_sha256"]="d"*64;write_json(r,raw)
            with self.assertRaises(Block):w.approve_next(args(),prev,nxt,target)
            raw["next_wave_plan_sha256"]="c"*64;write_json(r,raw)
            self.assertTrue(w.approve_next(args(),prev,nxt,target))
            self.assertEqual((target/"next_wave_approval_receipt.json").read_bytes(),r.read_bytes())
    def test_full_driver_stops_before_second_submit(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);out=root/"out"
            a=SimpleNamespace(out=out,approve_batch=True,max_usd_total=1.0,max_usd_per_wave=.2,max_total_tokens=10000,
                              max_requests_per_wave=1,max_output_tokens=512,poll_seconds=0,reference_dir=root,queue=root/"queue")
            ps=[root/"m1",root/"m2"]
            plans=[{"inputs":{"9.999:P00"+str(i):{}},"requests":1,"plan_sha256":str(i)*64} for i in (1,2)]
            def save(t,p,b):t.mkdir(parents=True,exist_ok=True)
            def poll(arg):write_json(arg.out/"summary.json",{"plan_sha256":str(int(arg.out.name[-3:]))*64})
            def usage(t):return 10,.01,read_json(t/"summary.json")
            with patch.object(w,"queue_data",return_value=(ps,None)),patch.object(w,"build_plan",side_effect=[(p,{},None) for p in plans]),patch.object(w,"save_plan",side_effect=save),patch.object(w,"submit") as submit,patch.object(w,"poll",side_effect=poll),patch.object(w,"summarize_usage",side_effect=usage),patch("compile_text_batch_waves.compile_waves"):
                self.assertEqual(w.run(a),0)
                self.assertEqual(submit.call_count,1)
            self.assertEqual(read_json(out/"queue_status.json")["status"],"WAIT_INDEPENDENT_QUALITY_COST_APPROVAL_NOT_RELEASE")
            self.assertEqual(read_json(out/"queue_status.json")["next_wave_plan_sha256"],"2"*64)
    def test_one_approval_unlocks_exactly_one_next_wave(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);out=root/"out";first=out/"wave_001";first.mkdir(parents=True)
            write_json(first/"summary.json",{"plan_sha256":"1"*64})
            digest=sha((first/"summary.json").read_bytes())
            receipt=root/"quality.json"
            write_json(receipt,{"decision":"APPROVE_NEXT_WAVE","reviewed_summary_sha256":digest,
                "reviewed_plan_sha256":"1"*64,"next_wave_plan_sha256":"2"*64,
                "quality_checked":True,"cost_checked":True,"reviewer":"synthetic","notes":"synthetic checked"})
            a=SimpleNamespace(out=out,approve_batch=True,max_usd_total=1.0,max_usd_per_wave=.2,max_total_tokens=10000,
                max_requests_per_wave=1,max_output_tokens=512,poll_seconds=0,reference_dir=root,queue=root/"queue",
                approve_next_wave=digest,quality_receipt=receipt,quality_receipt_sha256=sha(receipt.read_bytes()))
            ps=[root/"m1",root/"m2",root/"m3"]
            plans=[{"inputs":{"9.999:P00"+str(i):{}},"requests":1,"plan_sha256":str(i)*64} for i in (1,2,3)]
            def save(t,p,b):t.mkdir(parents=True,exist_ok=True)
            def poll(arg):write_json(arg.out/"summary.json",{"plan_sha256":str(int(arg.out.name[-3:]))*64})
            def usage(t):return 10,.01,read_json(t/"summary.json")
            with patch.object(w,"queue_data",return_value=(ps,None)),patch.object(w,"build_plan",side_effect=[(p,{},None) for p in plans]),patch.object(w,"save_plan",side_effect=save),patch.object(w,"submit") as submit,patch.object(w,"poll",side_effect=poll),patch.object(w,"summarize_usage",side_effect=usage),patch("compile_text_batch_waves.compile_waves"):
                self.assertEqual(w.run(a),0)
                self.assertEqual(submit.call_count,1)
                self.assertEqual(submit.call_args.args[0].out.name,"wave_002")
            self.assertEqual(read_json(out/"queue_status.json")["next_wave_plan_sha256"],"3"*64)
            self.assertTrue((out/"wave_002"/"next_wave_approval_receipt.json").is_file())
            self.assertFalse((out/"wave_003"/"next_wave_approval_receipt.json").exists())
if __name__=="__main__":unittest.main()
