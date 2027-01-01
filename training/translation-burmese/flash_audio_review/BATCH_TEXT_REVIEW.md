# Private Gemini Flash Batch text QA

This flow screens existing text, not translation generation, source audio verification or release. Use an authorized private Colab/runtime; private source, manifests, input/output and receipts stay on the authorized private Drive. Public GitHub contains only code and synthetic tests. Set GEMINI_API_KEY in the caller environment from secure secret storage; never print, embed or commit it.

## Private manifest

Manifest object: talk_id (e.g. 9.999 synthetic), allow_text_review true, review_mode TRILANGUAGE (or explicitly ENVI_ONLY), allowed_spans array, held_spans array, packets array of objects with path (confined relative path beside manifest) and sha256 (64 lowercase hex actual file bytes).

Packet headings must be separate exact lines "== P001 RAW ==", "== P001 EN ==", "== P001 VI ==", each followed by original literal text. ENVI_ONLY permits EN and VI only and does not assert Miến fidelity. No held spans are read or sent: do not pass a file containing any held sections. Stale hash, incomplete scope/language, extra or duplicate Pxxx and malformed section markers cause BLOCK. Three existing TSV references are selected by relevance and are hints, not auto replacements.

## CLI (Python 3.10+ standard library)

1. Offline plan (no API):

    python aon_batch_text_review.py plan --manifest /private/manifest.json --reference-dir /code/training/aung-thu-kha/references --out /private/batch_run --max-output-tokens 1536

Confirm exact plan SHA, source scope, request count, conservative token and price estimate. Private outputs: plan.json, batch_request.json, requests.jsonl. Input reserve uses UTF-8 bytes plus guard margin, output including thinking tokens reserved. Batch price basis Jan 1 2027: $0.75/M input and $3.75/M output. Verify current official pricing and actual account budget. Client reserve is not a guaranteed billing cap.

2. Only after fresh owner approval of per-wave caps, submit once. Example caps below are synthetic, not preapproval for actual sources; substitute the owner-authorized limits.

    python aon_batch_text_review.py submit --manifest /private/manifest.json --reference-dir /code/training/aung-thu-kha/references --out /private/batch_run --max-output-tokens 1536 --max-requests 1 --max-total-tokens 10000 --max-usd 0.02 --count-tokens --approve-batch

Optional --count-tokens performs token-count preflight with a reserve margin. One inline Batch with precisely one request per span; no Standard or Flex fallback. Inline payload <19 MB. Split larger input into non-overlapping allowed slices, each with independent manifest and budget; aggregate all wave budgets at coordinator, not independently unlimited. Job marker determined by exact canonical plan/request digest; check provider list and lock/STARTED_UNKNOWN checkpoint before a single POST. After interruption never retry submission, delete lock, or guess billing; reconcile exact job by polling. For failures before POST, coordinate a fresh authorized attempt, not an automatic retry.

3. Poll and compile:

    python aon_batch_text_review.py poll --out /private/batch_run --poll-seconds 600
    python aon_batch_text_review.py compile --out /private/batch_run

Poll is read-only, maps REST and SDK Batch states, verifies pinned operation. WAIT_PROVIDER means still pending. On success saves provider_response.json (persisted parsed/reserialized provider JSON, not exact HTTP wire bytes) with SHA pin and compiles. Compile is offline and rechecks request/source/evidence pins. Each response must have the appropriate identity and exact source and target quoted anchors; BEFORE must be literal unless explicit omission. Invalid responses HOLD. No model output changes source automatically.

Outputs: receipts/Pxxx.json per span grounded findings, hashes, model decision and usage; review_progress.csv; candidate_findings.csv (candidate before/after, not accepted delta list); summary.json, hashes and usage-derived estimated Batch USD (not actual invoice). Check source and model quality; only independent reviewer may decide exact accepted delta. Then run existing verify_exact_delta.py against pinned original/candidate and independently accepted spec. Audio/role/timing/rights/TTS not certified.

## Compile multiple waves (offline)

Private wave manifest object: {"waves":[{"path":"relative_wave_dir","plan_sha256":"...","summary_sha256":"..."}]}. Optionally add prior_accepted object with path and sha256 pointing to normalized private CSV with columns talk_id,span_id,target_lang,before,after from previously independently accepted receipts. Do not invent prior accepted entries. Wave paths must be confined under wave manifest folder.

    python compile_text_batch_waves.py --manifest /private/waves.json --out /private/combined

Checks exact wave summary, plan digest, compiled CSV SHA and span receipt SHA, verifies candidate findings against receipt, blocks duplicate talk+span across waves. Builds combined_review_progress.csv, combined_candidate_findings.csv, combined_summary.json. Compares prior deltas only if explicit prior pin supplied; conflicts flagged, matching prior deltas remain subject to version verification. Unknown usage makes overall cost UNKNOWN with known subtotal. All results private; no sheet writes or autoapproval.

## Unit tests

    python -m unittest -v test_aon_batch_text_review.py test_compile_text_batch_waves.py

Official references: https://ai.google.dev/gemini-api/docs/batch-api and https://ai.google.dev/gemini-api/docs/pricing.

## Chạy tuần tự nhiều wave với ngân sách cộng dồn

Run `run_text_batch_waves.py` with a private, pinned queue (same directory as
the wave manifests):

```json
{"waves":[{"manifest":"synthetic_wave_01.json","sha256":"<exact SHA256>"},{"manifest":"synthetic_wave_02.json","sha256":"<exact SHA256>"}]}
```

```bash
python run_text_batch_waves.py --queue /private/wave_queue.json \
 --reference-dir /repo/training/aung-thu-kha/references --out /private/batch_run \
 --max-usd-total APPROVED_TOTAL --max-usd-per-wave APPROVED_WAVE_CAP \
 --max-total-tokens APPROVED_TOKENS --max-requests-per-wave 12 \
 --max-output-tokens 2048 --poll-seconds 600 --approve-batch
```

Use only after the owner has authorized the task, secret, and fresh caps.
Each wave uses provider countTokens preflight; the runner will not submit the
next wave if a preceding wave is pending, has invalid model responses, has
unknown usage, or cumulative caps would be exceeded. Re-running the same
command with the same exact queue and private output path resumes by polling
existing jobs. Do not remove state/locks or create a fresh output directory to
retry an ambiguous paid attempt. Published price is an estimate, not billing
dashboard proof. The workflow writes `queue_status.json`, pinned
`completed_waves.json`, each wave's receipts, and `combined/` with merged
span-level progress, candidate findings, source/delta comparison flags and
cost summary. Compare accepted deltas with the existing exact-delta verifier;
do not auto-apply a model's candidate edits. The private input and outputs
must not be stored in the public repo or printed to Actions logs.

For a Colab runtime use [AON_Batch_Text_Review.ipynb](../AON_Batch_Text_Review.ipynb).
The notebook defaults to dry-run; input owners supply the exact private queue
path and securely configured Secret. The public GitHub Actions workflow
demonstrates synthetic key/API/Batch only; it cannot access private Drive
without a separately authorized private transport.
