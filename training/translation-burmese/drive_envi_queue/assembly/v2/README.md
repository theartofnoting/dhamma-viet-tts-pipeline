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

## V2 alternate provenance (offline; V1 provider route unchanged)

A frozen plan can predate a later source-text review. Two alternative checkpoint types use the pinned authoritative EN allowlist snapshot (exact job manifest SHA, exact source SHA, full eligible IDs and Burmese SHA). A prior paid attempt HOLD may be used for **internal source-only assembly** if its source text is independently eligible; this does not permit provider replay. An independently reviewed VI gate still requires every source-text check and no unresolved issue.

### INTERNAL_RECOVERY_REVIEWED

```python
ev = {
  "provenance": "INTERNAL_RECOVERY_REVIEWED",
  "en_review": descriptor(root, exact_en_allowlist_snapshot),
  "candidate": descriptor(root, immutable_internal_vi_candidate),
  "candidate_receipt": descriptor(root, internal_author_receipt),
  "editorial": descriptor(root, independently_reviewed_corrected_vi),
  "vi_review": descriptor(root, independent_internal_review_receipt),
  "clearance": descriptor(root, normalized_independent_private_clearance),
  # "marker_mode": "MASKED_JOB"  # default, exact source marker literals
}
assembler.checkpoint(group, ev)
```

The author receipt ties candidate SHA to exact source job/English, confirms external paid calls 0 and no mutation. Independent receipt scope is `PRIVATE_INDEPENDENT_VI_TEXT_QA_INTERNAL_RECOVERY` and decision `PASS_PRIVATE_VI_TEXT_FIDELITY_WITH_DETACHED_EDITS`, including exact source and original candidate hashes, bytes, per-P body lines/counts, uncertainty/recit parity, reviewed corrected text hash and counted reversible edits. The normalized gate uses existing independent root evidence, not a new self-review. Required additions to ordinary gate fields:

- provenance `INTERNAL_RECOVERY_REVIEWED`
- `independent_receipt_sha256` exact formal receipt
- `candidate_sha256`, `candidate_receipt_sha256`, `external_paid_calls: 0`
- Explicitly **no** `provider_finish` field; do not invent STOP for internal recovery.
- `audio_certified:false`, `public_release:false`.

Exact edit replay, source-text role/privacy/chant/gap and complete-output checks, original/restored marker ordering including source-slip/repetition annotations are verified. Old provider failed/truncated artifacts remain unchanged.

### EXHAUSTED_STANDARD_SPLIT_MERGED

```python
ev = {
  "provenance": "EXHAUSTED_STANDARD_SPLIT_MERGED",
  "en_review": descriptor(root, exact_en_allowlist_snapshot),
  "merged": descriptor(root, exact_corrected_merged_vi),
  "vi_review": descriptor(root, independent_split_qa_receipt),
  "reconciliation": descriptor(root, approved_exhaustion_and_child_reconciliation),
  "children": [
    {"id": pid, "provider_text": descriptor(root, immutable_companion_vi),
     "editorial": descriptor(root, edited_child_vi),
     "review": descriptor(root, child_editorial_receipt)}
    # repeat for every ordered child exactly once
  ],
  "clearance": descriptor(root, normalized_independent_private_clearance)
}
assembler.checkpoint(group, ev)
```

The parent is **not** a provider success. Reconciliation mode must explicitly be `EXHAUSTED_STANDARD_CHILDREN`, exact parent exhaustion/summary SHA and each child provider response/draft/settlement SHA must match the formal independent split QA receipt (`PRIVATE_INDEPENDENT_VI_SEMANTIC_QA_DETACHED_ASSEMBLY`). The normalized independent gate carries `parent_provider_success:false`, `parent_exhaustion_confirmed:true`, exact `reconciliation_sha256` and ordered `provider_children` entries with `id, source_sha256, provider_http:200, finish:"STOP", tier:"standard", response_sha, draft_sha, settlement_sha`. The verified provider metadata evidence is recorded in native receipt; if raw responses are not locally present, their byte contents are not claimed locally verified. Never normalize based on unverified provider status.

Each child source matches the exact separator-inclusive source slice; each original provider companion and editorial text is hashed and checked against formal independent reviewer evidence; each counted editorial change is replayed in both recorded receipts. Child P IDs, markers, normalized review line counts and source SHA must agree. Corrected children must form the exact merged bytes (one LF between full blocks). Missing, duplicate or reordered children, non-STOP, wrong metadata/source SHA, fake parent success, altered text or unresolved review gates block checkpoint. The merged VI remains source-text private-only.

## V2 real regression and synthetic tests

28/28 tests passed (18 unchanged V1 + 10 V2). Includes internal-fake-STOP rejection, source/receipt mismatch, missing/duplicate split child, non-STOP, fake parent success, wrong child provider SHA, wrong merged text, unresolved privacy, and recover from persistent backup with local artifacts/state missing. Real 1.042 validated three exact group checkpoints in a **copy** of V1 state: 9/11 P IDs accepted as source-text private draft. P010–011 were absent at check; no final EN/VI emitted. This does not certify audio, timestamps, speaker, complete article, rights, TTS or public release. Push only V2 code/tests/README, never the REAL_* artifacts.
