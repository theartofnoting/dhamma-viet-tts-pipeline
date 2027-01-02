"""Synthetic tests for queue orchestration. No network or real ASR."""
import csv
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import wave

ASR=pathlib.Path(__file__).resolve().parents[2]/"asr-burmese"
sys.path.insert(0,str(ASR))
import elevenlabs_bulk_queue as q

class QueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name); self.out=self.root/"out"
        self.queue=self.root/"queue.csv"
        self.clip=self.root/"clip.wav"
        with wave.open(str(self.clip),"wb") as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b"\0"*256000)
        self.source=hashlib.sha256(b"synthetic source").hexdigest()
        self.clip_sha=q.digest(self.clip.read_bytes())
        tiny={"status":"MACHINE_EVIDENCE_ONLY_NOT_AUDIO_PASS",
              "model":"TinyASR","model_revision":q.cmp.TINY_REV,
              "source_id":"synthetic-source","source_sha256":self.source,
              "clip_sha256":self.clip_sha,"clip_original_sec":[100,108],
              "words":[{"text":"neutral","start":102,"end":103}]}
        self.tiny=self.root/"tiny.json";self.tiny.write_bytes(q.canonical(tiny))
        self.row={"target_id":"synthetic-1","talk":"synthetic","raw_locator":"RAW100",
                  "source_id":"synthetic-source","source_sha256":self.source,"source_bytes":"1000",
                  "source_duration_s":"200","clip_start_s":"100","clip_end_s":"108",
                  "clip_sha256":self.clip_sha,"clip_file_name":"clip.wav","scope_status":q.OWNER,
                  "owner_approved":"true","holds":"[]","scope_receipt":"synthetic owner reference",
                  "tiny_receipt_id":"","tiny_receipt_path":"tiny.json","tiny_receipt_sha256":q.digest(self.tiny.read_bytes()),
                  "scribe_receipt_id":"","scribe_receipt_path":"","scribe_receipt_sha256":"",
                  "processing_state":q.NEW,"owner_resolution":""}
    def write_queue(self,*rows):
        with self.queue.open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(self.row));w.writeheader();w.writerows(rows)
    def runq(self,**kw):
        return q.run_queue(self.queue,self.root,self.out,**kw)
    def adapter(self,fail=False):
        outer=self
        class Fake:
            calls=0
            def quota_snapshot(self):
                return {"tier":"free","allow_overage":False,"allow_extension":False,"remaining_credits":1000}
            def submit_once(self,clip,out,meta):
                self.calls+=1
                assert list((out/"bulk_queue_attempts").glob("*.reserved.json"))
                if fail:raise RuntimeError("unknown transport")
                payload={"gate":"MACHINE_EVIDENCE_ONLY_NO_AUDIO_PASS","request_status":200,
                         "provider_language":"mya","receipt":meta,"text":"neutral",
                         "out_of_range_words_rejected":0,
                         "words":[{"text":"neutral","original_sec":[102,103],"clip_relative_sec":[2,3]}]}
                (out/"AON_ELEVEN_synthetic.json").write_bytes(q.canonical(payload))
        return Fake()
    def exec(self,adapter,**kw):
        return self.runq(execute=True,adapter=adapter,max_jobs=1,max_seconds=8,
                         credit_per_second=1,reserve_credits=0,**kw)
    def test_actual_notebook_all_code_cells_compile(self):
        notebook=json.loads((ASR/"AON_ElevenLabs_Bulk_Queue.ipynb").read_text(encoding="utf-8"))
        cells=[c for c in notebook["cells"] if c["cell_type"]=="code"]
        self.assertGreaterEqual(len(cells),3)
        for i,cell in enumerate(cells):
            source="".join(cell["source"]) if isinstance(cell["source"],list) else cell["source"]
            compile(source,f"notebook-code-cell-{i}","exec")

    def test_notebook_fresh_source_loader_ignores_old_module(self):
        import ast, types
        notebook=json.loads((ASR/"AON_ElevenLabs_Bulk_Queue.ipynb").read_text(encoding="utf-8"))
        tree=ast.parse("".join(notebook["cells"][-1]["source"]))
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_fresh_source")
        ns={"types":types,"sys":sys}
        exec(compile(ast.Module(body=[node],type_ignores=[]),"fresh-loader","exec"),ns)
        name="synthetic_fresh_source_test"
        path=self.root/"fresh.py"
        try:
            path.write_text("value=1\n")
            self.assertEqual(ns["_fresh_source"](name,path).value,1)
            path.write_text("value=2\n")
            self.assertEqual(ns["_fresh_source"](name,path).value,2)
        finally:
            sys.modules.pop(name,None)

    def test_entrypoint_dry_never_posts(self):
        self.write_queue(self.row)
        p=subprocess.run([sys.executable,str(ASR/"elevenlabs_bulk_queue.py"),str(self.queue),str(self.root),str(self.out)],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout),{"READY_DRY_RUN":1})
        self.assertFalse((self.out/"bulk_queue_attempts").exists())
    def test_existing_id_skipped_no_provider(self):
        self.write_queue(dict(self.row,scribe_receipt_id="existing",processing_state="PROCESSED"))
        a=self.adapter()
        r=self.exec(a)
        self.assertEqual(r["counts"],{"SKIP_EXISTING":1});self.assertEqual(a.calls,0)
    def test_missing_historical_local_receipt_is_skip_not_retry(self):
        self.write_queue(dict(self.row,scribe_receipt_id="existing",scribe_receipt_path="gone.json",
                              scribe_receipt_sha256="f"*64,processing_state="PROCESSED"))
        a=self.adapter();r=self.exec(a)
        self.assertEqual(r["counts"],{"SKIP_EXISTING":1})
        self.assertEqual(r["targets"][0]["reason"],"EXISTING_REFERENCE_NO_LOCAL_READBACK_NO_RETRY")
        self.assertFalse(r["targets"][0]["scribe_receipt_sha256"]);self.assertEqual(a.calls,0)

    def test_historical_receipt_precedes_owner_notes(self):
        self.write_queue(dict(self.row,scribe_receipt_id="existing",processing_state="PROCESSED_NO_RETRY",
                              owner_resolution="NONE_SEMANTIC_DECISION_IN_SCOPED_LEDGER"))
        a=self.adapter();r=self.exec(a)
        self.assertEqual(r["counts"],{"SKIP_EXISTING":1});self.assertEqual(a.calls,0)

    def test_owner_hold_and_same_physical_historical_clip(self):
        self.write_queue(dict(self.row,target_id="old",owner_resolution="owner decision"),self.row)
        a=self.adapter()
        r=self.exec(a)
        self.assertEqual(r["counts"],{"SKIP_OWNER":1,"HOLD":1});self.assertEqual(a.calls,0)
    def test_new_approved_collected_and_resume(self):
        self.write_queue(self.row);a=self.adapter()
        r=self.exec(a)
        self.assertEqual(r["counts"],{"COLLECTED":1});self.assertEqual(a.calls,1)
        r=self.exec(a)
        self.assertEqual(r["counts"],{"SKIP_EXISTING":1});self.assertEqual(a.calls,1)
        for k in q.NO_FLAGS:self.assertIs(r["targets"][0][k],False)
    def test_ambiguous_post_no_retry(self):
        self.write_queue(self.row);a=self.adapter(fail=True)
        self.assertEqual(self.exec(a)["counts"],{"HOLD":1})
        self.assertEqual(self.exec(a)["targets"][0]["reason"],"PRIOR_ATTEMPT_OR_RESERVATION_NO_RETRY")
        self.assertEqual(a.calls,1)
    def test_wrong_wav_pin_and_scope_hold_no_post(self):
        a=self.adapter()
        self.write_queue(dict(self.row,clip_sha256="f"*64))
        self.assertEqual(self.exec(a)["counts"],{"HOLD":1})
        self.write_queue(dict(self.row,holds="PRIVACY"))
        self.assertEqual(self.exec(a)["counts"],{"HOLD":1});self.assertEqual(a.calls,0)
    def test_wrong_tiny_receipt_no_post(self):
        self.write_queue(dict(self.row,tiny_receipt_sha256="f"*64));a=self.adapter()
        self.assertEqual(self.exec(a)["counts"],{"HOLD":1});self.assertEqual(a.calls,0)
    def test_unknown_quota_no_reservation(self):
        self.write_queue(self.row);a=self.adapter()
        a.quota_snapshot=lambda:{"remaining_credits":10000}
        self.assertEqual(self.exec(a)["targets"][0]["reason"],"QUOTA_OR_OVERAGE_UNKNOWN")
        self.assertEqual(a.calls,0);self.assertFalse((self.out/"bulk_queue_attempts").exists())
    def test_legacy_provider_record_no_redispatch(self):
        self.write_queue(self.row);a=self.adapter()
        self.out.mkdir();attempts=self.out/"AON_ElevenLabs_attempts_PRIVATE";attempts.mkdir()
        (attempts/"old.json").write_bytes(q.canonical({"clip_sha256":self.clip_sha}))
        self.assertEqual(self.exec(a)["targets"][0]["reason"],"PRIOR_ATTEMPT_OR_RESERVATION_NO_RETRY")
        self.assertEqual(a.calls,0)

    def test_existing_text_context_no_retry(self):
        self.write_queue(dict(self.row,scribe_receipt_id="existing",processing_state="PROCESSED"))
        ctx=self.root/"ctx.csv"
        ctx.write_text("target_id,processing_state,deepseek_receipt_id\nsynthetic-1,PROCESSED_NO_RETRY,old-text\n")
        class Deep:
            hard_token_cap=100
            hard_cost_cap_usd=.01
            def review_once(self,*args): raise AssertionError("must not be sent")
        r=self.runq(context_csv=ctx,deepseek_adapter=Deep(),deepseek_execute=True,max_deepseek_jobs=1)
        self.assertEqual(r["targets"][0]["deepseek_status"],"SKIP_TEXT_EXISTING_OR_NOT_EXPLICITLY_READY")

    def test_live_lock_prevents_disjoint_cap_race(self):
        self.write_queue(self.row);self.out.mkdir();a=self.adapter()
        (self.out/"bulk_queue_live.lock").write_text("prior active writer")
        with self.assertRaisesRegex(q.Hold,"ANOTHER_OR_STALE_LIVE_RUN_NO_POST"):
            self.exec(a)
        self.assertEqual(a.calls,0)
        self.assertEqual((self.out/"bulk_queue_live.lock").read_text(),"prior active writer")

    def test_concurrent_fake_adapter_cannot_overspend(self):
        import threading
        self.write_queue(self.row);a=self.adapter();b=self.adapter()
        arrived=threading.Event();release=threading.Event();error=[]
        original=a.quota_snapshot
        def blocking_quota():
            arrived.set()
            if not release.wait(5):raise RuntimeError("test synchronization")
            return original()
        a.quota_snapshot=blocking_quota
        def first():
            try:self.exec(a)
            except Exception as e:error.append(e)
        t=threading.Thread(target=first);t.start()
        try:
            self.assertTrue(arrived.wait(5))
            # Disjoint clip and queue share the same output lifetime cap.
            other=self.root/"second.csv"
            with other.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=list(self.row));w.writeheader();w.writerow(dict(self.row,target_id="second",clip_sha256="e"*64))
            with self.assertRaisesRegex(q.Hold,"ANOTHER_OR_STALE_LIVE_RUN_NO_POST"):
                q.run_queue(other,self.root,self.out,execute=True,adapter=b,max_jobs=1,max_seconds=8,credit_per_second=1,reserve_credits=0)
        finally:
            release.set();t.join(5)
        self.assertFalse(error);self.assertEqual(a.calls,1);self.assertEqual(b.calls,0)

    def test_changed_text_context_cannot_retry_ambiguous_attempt(self):
        self.write_queue(self.row);a=self.adapter();self.exec(a)
        rec=self.out/"AON_ELEVEN_synthetic.json"
        receipt_sha=q.digest(rec.read_bytes())
        self.write_queue(dict(self.row,scribe_receipt_id="existing",processing_state="PROCESSED",
                              scribe_receipt_path="out/AON_ELEVEN_synthetic.json",scribe_receipt_sha256=receipt_sha))
        ctx=self.root/"ctx.csv"
        def put_context(before):
            excerpt={"raw_excerpt":"raw","tiny_excerpt":"tiny","scribe_excerpt":"scribe","before_context":before,"after_context":"after"}
            row={"target_id":"synthetic-1","processing_state":"READY_APPROVED_MISSING_DEEPSEEK",
                 "scope_status":q.OWNER,"owner_approved":"true","holds":"[]","uncertainty_kind":"LEXICAL",
                 "context_sha256":q.digest(q.canonical(excerpt)),"scribe_receipt_sha256":receipt_sha,**excerpt}
            with ctx.open("w",newline="") as f:
                writer=csv.DictWriter(f,fieldnames=list(row));writer.writeheader();writer.writerow(row)
        class Deep:
            hard_token_cap=100;hard_cost_cap_usd=.01;calls=0
            def review_once(self,*args):
                self.calls+=1;raise RuntimeError("ambiguous text result")
        d=Deep();put_context("first")
        self.assertEqual(self.runq(context_csv=ctx,deepseek_adapter=d,deepseek_execute=True,max_deepseek_jobs=2)["targets"][0]["deepseek_status"],"TEXT_HOLD_NO_RETRY")
        put_context("changed")
        self.assertEqual(self.runq(context_csv=ctx,deepseek_adapter=d,deepseek_execute=True,max_deepseek_jobs=2)["targets"][0]["deepseek_status"],"PRIOR_TEXT_ATTEMPT_NO_RETRY")
        self.assertEqual(d.calls,1)

if __name__=="__main__":unittest.main()
