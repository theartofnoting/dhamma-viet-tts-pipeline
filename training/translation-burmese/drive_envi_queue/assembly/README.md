# AON offline talk assembly (private text only)

This is an offline gate for assembling already-approved Burmese→EN→VI text work. It does **not** invoke Gemini, create a Drive runtime, upload, align audio, authorize publishing, or change original chunks. `VI_TEXT_DRAFT_HOLD` is a provider/structural draft status only; independent editorial/source-text review is still required. All final receipts retain `HOLD_AUDIO_TIMESTAMPS_RIGHTS_PUBLICATION_NOT_CERTIFIED`.

## Freeze plan and append reviewed chunks

Create one plan per talk from the authoritative plan's complete ordered IDs (starting P001), **not** from successful jobs alone. Each group is a contiguous partition. Freeze exact EN source file SHA-256 and original ordered blocks, exact worker job JSON SHA, and exact EN review receipt SHA. Do not use group list inferred from available results. The plan cannot change in the same state/backup directory; a changed authorized plan needs a new version/directory, preserving all previous bytes.

```json
{
  "schema": 1, "talk": "1.999", "source_text_only": true,
  "expected_ids": ["P001", "P002"],
  "en_sources": [{"path":"relative/EN.txt","sha256":"<64 hex>"}],
  "groups": [
    {"ids":["P001"],"job":{"path":"queue/JOB_1.999_P001-P001_<hash>.json","sha256":"<64 hex>"},"en_review":{"path":"review/en/P001.json","sha256":"<64 hex>"}},
    {"ids":["P002"],"job":{"path":"queue/JOB_1.999_P002-P002_<hash>.json","sha256":"<64 hex>"},"en_review":{"path":"review/en/P002.json","sha256":"<64 hex>"}}
  ]
}
```

Source files can be multiple exact contiguous blocks; optional `header_sha256` pins the precise header preceding P001. Joining blocks uses one LF, not an invented sentence. Source EN group jobs must equal the original block concatenation (or reversible `marker_map` restoration). Burmese can appear in restored private uncertainty evidence only; never use this article output as public-ready.

Generic independent EN receipt:

```json
{"decision":"EN_TEXT_QA_PRIVATE_PASS","reviewer_role":"INDEPENDENT","unresolved":[],"talk":"1.999","ids":["P001"],"original_source_sha256":"<original group text>","job_source_sha256":"<masked English job text>","job_sha256":"<job artifact>"}
```

After a worker result arrives, independent reviewer verifies full semantic fidelity and supplies the exact receipt below; a formal `INDEPENDENT` label is **not** proof by itself, so the orchestrator must restrict receipt creation to the actual reviewer and verify the reviewer did the work. Never create this receipt from structural counts, provider self-review, or a missing source. The reviewer certifies provider STOP based on actual provider receipt, not just a well-formed response.

```json
{
  "decision":"VI_TEXT_QA_PRIVATE_PASS","reviewer_role":"INDEPENDENT",
  "talk":"1.999","ids":["P001"],"job_source_sha256":"<masked EN job text>",
  "original_source_sha256":"<original group EN text>",
  "result_sha256":"<immutable worker VI JSON artifact>",
  "reviewed_text_sha256":"<exact VI string bytes OR editorial text bytes>",
  "provider_finish":"STOP","unresolved":[],
  "checks":{"semantic_fidelity":true,"privacy_text":true,"speaker_roles_text":true,"chant_markers":true,"source_gaps":true,"complete_output":true}
}
```

All checks are source-text only. Unresolved privacy, role, original-recitation policy, omitted/gap/truncated content must remain HOLD, not concealed by masking. The mask map must restore the exact original EN and exact VI marker positions, and can modify only protected marker contents. An optional editorial text is pinned to the original provider result using the independent review. Existing native `PRIVATE_VI_SEMANTIC_FIDELITY_PASS_EDITORIAL_CORRECTED` also replays the exact sequential edit offsets and requires independent normalized clearance as a separate receipt; no fabrication of legacy fields.

## Worker integration

Once one group has completed and the independent QA is durable:

```python
from aon_talk_assembler import Assembler, descriptor

a = Assembler(root_path, plan_path, state_dir, backup_dir)
ev = {"result": descriptor(root_path, worker_vi_json),
      "vi_review": descriptor(root_path, independent_vi_receipt)}
# if editorial text approved:
# ev["editorial"] = descriptor(root_path, approved_editorial_txt)
# if legacy editorial QA receipt instead of generic:
# ev["clearance"] = descriptor(root_path, normalized_independent_clearance_json)
a.checkpoint("P001-P003", ev)
r = a.assemble()
# r.status HOLD: continue next independent group, never send "complete".
# only r.status ASSEMBLED_PRIVATE_TEXT_DRAFT_ONLY: full private EN+VI bytes exist,
# still require audio alignment/source fidelity, rights, public QA and release.
```

Use absolute root, plan, state and backup paths. One designated writer (Drive mount is not a distributed lock). The API copies each exact source/job/result/review/editorial artifact into content-addressed backup blobs, reads it back, writes an immutable group checkpoint backup-first, then primary. Next job may start only after checkpoint returns/readback succeeds. If the Colab VM times out after backup, pass the same persistent plan/state/backup and call `assemble()` again: it restores missing primary checkpoints and uses exact backed-up blobs without regenerating. A lock directory left by abrupt termination must be reconciled by the orchestrator **after confirming no live writer**, then retried; no second writer while lock is present. This code uses sibling temp+fsync+rename with readback; it is not a guarantee of cloud-sync durability outside the accessible mount. The separate backup must be independently persistent, not just a second ephemeral local directory.

`HOLD_<receipt hash>_PRIVATE.json` is immutable, no partial article emitted. Final receipt is written last, and rerunning exact plan/checkpoints writes no duplicates, yielding exact same EN/VI hashes. Do not use old final artifacts after a current invocation returns HOLD. The actual worker/automation should skip any group whose exact accepted checkpoint is verified after restart, not retranslate it.

CLI: `python aon_talk_assembler.py --root ROOT --plan PLAN --state STATE --backup BACKUP [--group P001-P003 --evidence EVIDENCE_JSON]`. Exit 0 only full private assembly; exit 2 HOLD. Tests: `python -m unittest -v test_aon_talk_assembler.py`. No actual Drive network/API call is performed by these tests.

## Actual 1.042 dry run

Exact 11-P plan generated from four existing EN groups, source and job hashes read. Only P004–006 currently has a VI result and existing independent editorial receipt; exact native edits replayed to the editorial file. Other 8 P IDs have no VI result. Initial native receipt did not have all normalized gate fields (STOP, source-text role/privacy/chant/gap clearances); the strict checkpoint initially failed closed. After the actual independent verifier supplied exact provider and source-text review evidence, an explicitly scoped normalized clearance was created and P004–006 checkpoint passed. The real dry run has one verified group and eight remaining P IDs absent (P001–003/P007–011), so the complete article is HOLD and no final EN/VI outputs exist. This is not an acoustic/public approval or a claim about missing raw audio. Real plan, state, backup, and all user data are private test artifacts: **push code/tests/README only**, not any REAL_* artifact or private content.
