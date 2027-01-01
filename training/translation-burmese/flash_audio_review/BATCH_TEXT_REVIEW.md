# Private Gemini Flash Batch text QA

This flow screens existing text, not translation generation, source audio verification or release. Use an authorized private Colab/runtime; private source, manifests, input/output and receipts stay on the authorized private Drive. Public GitHub contains only code and synthetic tests. Set GEMINI_API_KEY in the caller environment from secure secret storage; never print, embed or commit it.

## Private manifest

Manifest object: talk_id (e.g. 9.999 synthetic), allow_text_review true, review_mode TRILANGUAGE (or explicitly ENVI_ONLY), allowed_spans array, held_spans array, packets array of objects with path (confined relative path beside manifest) and sha256 (64 lowercase hex actual file bytes).

Packet headings must be separate exact lines "== P001 RAW ==", "== P001 EN ==", "== P001 VI ==", each followed by original literal text. ENVI_ONLY permits EN and VI only and does not assert Miến fidelity. No held spans are read or sent: do not pass a file containing any held sections. Stale hash, incomplete scope/language, extra or duplicate Pxxx and malformed section markers cause BLOCK. Three existing TSV references are selected by relevance and are hints, not auto replacements.

## Tự dọn bản nháp trước khi rà

`plan`, `submit` và runner đều BLOCK nếu bản Anh/Việt còn rác do xuất file (số chú thích NotebookLM, dấu `\`, nhãn đoạn thừa). Dọn bằng một lệnh, offline, không tốn phí:

```bash
python clean_drafts.py --queue /private/wave_queue.json --out /private/clean
```

Sau đó dùng `/private/clean/queue.json`. Cũng nhận `--manifest`, hoặc `--en EN.txt --vi VI.txt [--raw RAW.txt]` cho bản nháp dạng `[P001 EN] … [P001 END]`. File gốc không bị sửa. Notebook Colab chạy bước này tự động.

Mỗi quy tắc trong `draft_rules.py` chỉ có hai kết quả, ghi ở `clean_report.csv`:

| Kết quả | Khi nào | Ví dụ |
|---|---|---|
| `FIXED` | Chứng minh được là rác, nên xóa | `phải không 13, 15?` lặp cuối câu, `[1, 2]`, `¹²`, `\.`, `## ENGLISH`, `**P001**` |
| `ASK_PERSON` | Có thể là lời giảng, nên giữ nguyên và báo người | Số có trong bản Miến, số ở EN và VI khác nhau, thiếu số của bản Miến, lệch số dấu UNCERTAIN, còn chữ Miến, câu lặp |

**Tần suất chỉ là dấu hiệu, không chứng minh đó là chú thích.** Một số (trong ngoặc, số mũ hay số trần) chỉ bị xóa khi có đủ cả hai: (1) đúng kiểu chú thích: đứng cuối mệnh đề, và cả bài có ít nhất ba nhóm trong ngoặc như vậy trong cùng ngôn ngữ hoặc số đó đã được chứng minh ở đoạn khác (số trần: kiểu nhóm này lặp ít nhất ba lần trong đoạn hoặc đã chứng minh; số trần đơn lẻ: thuộc một nhóm như thế hoặc lặp ít nhất ba lần); (2) đã đối chiếu được với bản Miến (của đoạn hoặc cả bài) và người giảng không nói số nào trong nhóm, cả bằng chữ số (kể cả `ဝ` gõ thay số 0) lẫn bằng chữ. Không có bản Miến, hoặc số là 0 hay từ 100 trở lên (chưa biết cách đọc) thì không kiểm được: giữ và hỏi. Số 1–9 mà chữ đọc của nó xuất hiện ở bất kỳ đâu trong bản Miến cũng được giữ. Cũng giữ khi từ đứng trước hoặc đơn vị đo cho thấy là số thật; với số lẻ trong ngoặc, khi đoạn Miến có một số từ 10 trở lên chưa khớp bản dịch (nếu chỉ có bản Miến cả bài thì chỉ tính số cùng số chữ số và trùng một chữ số cùng vị trí, như 18 và 88). Số được giữ mà đáng ngờ thì báo `CITATION_UNSURE`. Số trong ngoặc đã giữ ở một ngôn ngữ thì cũng được giữ ở ngôn ngữ kia trong cùng đoạn. Riêng nhãn công cụ dạng `【4†source】` được xóa ở mọi chỗ. Bản Miến không bao giờ bị sửa. Sau mỗi quy tắc, code tự so lại: chữ, tiếng Miến, dấu UNCERTAIN và mọi số khác phải còn nguyên, nếu không thì BLOCK.

Gặp dạng rác mới: thêm quy tắc vào `FIXERS` hoặc `ASKERS`, kèm một test phải bắt được và một test không được đụng vào.

Wave đã gửi trước khi có chốt này vẫn `poll` và `compile` bình thường. Muốn rà lại đoạn của wave đó thì dọn manifest gốc rồi lập kế hoạch mới, không dùng `prepare_retry_queue.py` với chữ chưa dọn.

## CLI (Python 3.10+ standard library)

1. Offline plan (no API):

    python aon_batch_text_review.py plan --manifest /private/manifest.json --reference-dir /code/training/aung-thu-kha/references --out /private/batch_run --max-output-tokens 4096

Confirm exact plan SHA, source scope, request count, conservative token and price estimate. Private outputs: plan.json, batch_request.json, requests.jsonl. Input reserve uses UTF-8 bytes plus guard margin, output including thinking tokens reserved. Batch price basis Jan 1 2027: $0.75/M input and $3.75/M output. Verify current official pricing and actual account budget. Client reserve is not a guaranteed billing cap.

2. Only after fresh owner approval of per-wave caps, submit once. Example caps below are synthetic, not preapproval for actual sources; substitute the owner-authorized limits.

    python aon_batch_text_review.py submit --manifest /private/manifest.json --reference-dir /code/training/aung-thu-kha/references --out /private/batch_run --max-output-tokens 4096 --max-requests 1 --max-total-tokens 12000 --max-usd 0.03 --count-tokens --approve-batch

Optional --count-tokens performs token-count preflight with a reserve margin. One inline Batch with precisely one request per span; no Standard or Flex fallback. Inline payload <19 MB. Split larger input into non-overlapping allowed slices, each with independent manifest and budget; aggregate all wave budgets at coordinator, not independently unlimited. Job marker determined by exact canonical plan/request digest; check provider list and lock/STARTED_UNKNOWN checkpoint before a single POST. After interruption never retry submission, delete lock, or guess billing; reconcile exact job by polling. For failures before POST, coordinate a fresh authorized attempt, not an automatic retry.

3. Poll and compile:

    python aon_batch_text_review.py poll --out /private/batch_run --poll-seconds 600
    python aon_batch_text_review.py compile --out /private/batch_run

Poll is read-only, maps REST and SDK Batch states, verifies pinned operation. WAIT_PROVIDER means still pending. On success saves provider_response.json (persisted parsed/reserialized provider JSON, not exact HTTP wire bytes) with SHA pin and compiles. Compile is offline and rechecks request/source/evidence pins. Each response must have the appropriate identity and exact source and target quoted anchors; BEFORE must be literal unless explicit omission. Invalid responses HOLD. No model output changes source automatically.

Outputs: receipts/Pxxx.json per span grounded findings, hashes, model decision and usage; review_progress.csv; candidate_findings.csv (candidate before/after, not accepted delta list); summary.json, hashes and usage-derived estimated Batch USD (not actual invoice). Check source and model quality; only independent reviewer may decide exact accepted delta. Then run existing verify_exact_delta.py against pinned original/candidate and independently accepted spec. Audio/role/timing/rights/TTS not certified.

## Compile multiple waves (offline)

Private wave manifest object: {"waves":[{"path":"relative_wave_dir","plan_sha256":"...","summary_sha256":"..."}]}. Optionally add prior_accepted object with path and sha256 pointing to normalized private CSV with columns talk_id,span_id,target_lang,before,after from previously independently accepted receipts. Do not invent prior accepted entries. Wave paths must be confined under wave manifest folder.

    python compile_text_batch_waves.py --manifest /private/waves.json --out /private/combined

Checks exact wave summary, plan digest, compiled CSV SHA and span receipt SHA, verifies candidate findings against receipt, blocks duplicate talk+span across waves. Builds combined_review_progress.csv, combined_candidate_findings.csv, combined_summary.json. Compares prior deltas only if explicit prior pin supplied; conflicts flagged, matching prior deltas remain subject to version verification. With no prior input, comparison is NOT_COMPARED_NO_PRIOR_INPUT and prior conflict, exact-match and no-match counts are null (not zero); with a valid pinned prior CSV, even a header-only explicit prior is COMPARED_NO_MATCH where no key matches. Summary records prior input SHA, row count and comparison counts. Unknown usage makes overall cost UNKNOWN with known subtotal. All results private; no sheet writes or autoapproval.

## Unit tests

    python -m unittest -v test_aon_batch_text_review.py test_compile_text_batch_waves.py test_run_text_batch_waves.py test_prepare_retry_queue.py

Official references: https://ai.google.dev/gemini-api/docs/batch-api and https://ai.google.dev/gemini-api/docs/pricing.

## Chạy tuần tự nhiều wave với ngân sách cộng dồn

Run `run_text_batch_waves.py` with a private, pinned queue (same directory as
the wave manifests). Optional prior_accepted points to an independently accepted private delta CSV with path + SHA-256 pin, using the exact normalized fields specified above. The runner validates it before any paid request. It copies the exact bytes privately to the output folder under a digest-derived name, persists the relative path and pin in completed_waves.json and rejects prior-input changes on resume:

```json
{"waves":[{"manifest":"synthetic_wave_01.json","sha256":"<exact SHA256>"},{"manifest":"synthetic_wave_02.json","sha256":"<exact SHA256>"}],"prior_accepted":{"path":"optional_private_prior.csv","sha256":"<exact SHA256>"}}
```

```bash
python run_text_batch_waves.py --queue /private/wave_queue.json \
 --reference-dir /repo/training/aung-thu-kha/references --out /private/batch_run \
 --max-usd-total APPROVED_TOTAL --max-usd-per-wave APPROVED_WAVE_CAP \
 --max-total-tokens APPROVED_TOKENS --max-requests-per-wave 12 \
 --max-output-tokens 4096 --poll-seconds 600 --approve-batch
```

Use only after the owner has authorized the task, secret, and fresh caps.
Each wave uses provider countTokens preflight; the runner will not submit the
next wave if a preceding wave is pending, has invalid model responses, has
unknown usage, or cumulative caps would be exceeded. **Default is pilot only.**
After each completed wave the runner compiles the pinned evidence and pauses
with WAIT_INDEPENDENT_QUALITY_COST_APPROVAL_NOT_RELEASE before any new wave.
Re-running the same command resumes an already submitted operation in poll-only
mode, but does not unlock a new wave. Do not remove state/locks or create a fresh output directory to
retry an ambiguous paid attempt. Published price is an estimate, not billing
dashboard proof. The workflow writes `queue_status.json`, pinned
`completed_waves.json`, each wave's receipts, and `combined/` with merged
span-level progress, candidate findings, source/delta comparison flags and
cost summary. Compare accepted deltas with the existing exact-delta verifier;
do not auto-apply a model's candidate edits. The private input and outputs
must not be stored in the public repo or printed to Actions logs.

## Independent quality/cost gate for the next wave

Read the private queue_status.json: required_reviewed_summary_sha256,
required_reviewed_plan_sha256 and next_wave_plan_sha256. A separate authorized
reviewer checks actual source/evidence, representative translation quality,
uncertainties, prior conflicts/usage and remaining budget. This reviewer must
not merely accept the model's decision. Create a private JSON receipt with
the exact hashes and an explicit decision (sample placeholders only):

    {
      "decision":"APPROVE_NEXT_WAVE",
      "reviewed_summary_sha256":"<actual previous summary SHA256>",
      "reviewed_plan_sha256":"<actual previous plan SHA256>",
      "next_wave_plan_sha256":"<actual next plan SHA256>",
      "quality_checked":true,
      "cost_checked":true,
      "reviewer":"<authorized independent reviewer>",
      "notes":"<actual quality and cost findings>"
    }

Compute the receipt SHA256 on exact bytes. Repeat the original command with
the same queue/caps/output and append:

    --approve-next-wave PREVIOUS_SUMMARY_SHA256 --quality-receipt /private/quality_receipt.json --quality-receipt-sha256 RECEIPT_SHA256

The three flags are mandatory together, and unlock just one new wave.
The driver saves the exact receipt copy and hash privately before any paid
submission. A stale/wrong summary, plan, pin or missing quality/cost assertion
blocks. Reviewer identity is an asserted record, not authenticated by code;
this gate does not grant publication or TTS approval. Already-submitted jobs
remain poll-only; new submissions cannot rely on an earlier wave's receipt.

For a Colab runtime use [AON_Batch_Text_Review.ipynb](../AON_Batch_Text_Review.ipynb).
The notebook defaults to dry-run; input owners supply the exact private queue
path and securely configured Secret. The public GitHub Actions workflow
demonstrates synthetic key/API/Batch only; it cannot access private Drive
without a separately authorized private transport.

## Truncation, thinking budget and accounting

A succeeded Batch can still contain invalid per-request output. Only provider
finishReason STOP plus exact JSON schema, identity, source/target anchors and
checks may produce a reviewed-text candidate. MAX_TOKENS is a truncated
response: never repair partial JSON, convert it to PASS or retry automatically.
All invalid model replies retain HOLD_INVALID_MODEL_RESPONSE.

Usage is collected separately from semantic validation, including replies with
MAX_TOKENS or bad evidence. Identity/usage mismatch, missing counts, or an
inconsistent provider total remains UNKNOWN_USAGE, never zero. Provider
reported service tier is retained separately from the fact of using the Batch
endpoint and from estimated Batch price; only the user's billing dashboard
can verify actual charges. The summary and CSV show actual reported tokens,
finish reasons, conservative estimated cost and scope outcomes independently.
If any invalid responses exist, the wave driver compiles completed evidence
and records spent tokens/cost before stopping with
QUALITY_HOLD_INVALID_MODEL_RESPONSE_NO_NEXT_WAVE. There is no automatic
resubmission or next-wave approval.

The request's max-output-tokens (512–4096) includes thinking plus final answer;
MEDIUM thinking with a 4096 cap is the default; the earlier 2048 and 1536
defaults left too little room for the answer under MEDIUM. For a newly approved smaller pilot only,
use an explicit LOW thinking level, or preserve MEDIUM and raise the bounded
output cap (up to 4096). Example extra flags for a *new* authorized pilot:
--thinking-level LOW --max-output-tokens 2048
or --thinking-level MEDIUM --max-output-tokens 4096.
LOW and MEDIUM are the available bounded options; the requested level and
output cap are part of the canonical request digest. A new setting requires
a fresh plan, independently approved budget and scoped quality gate; it must
never be used to conceal or automatically rerun a prior paid attempt.
Existing plan/response hashes remain intact. Test no more than a small pilot
first and examine completion rate, retained literal evidence and cost before
authorizing further requests.

## Chạy lại đoạn bị cắt (MAX_TOKENS): pilot trước, phần còn lại sau

`prepare_retry_queue.py` chỉ làm việc offline: không cần key, không gọi mạng, không gửi Batch.

1. Thư mục của wave lỗi phải có `plan.json`, `batch_request.json`, `state.json`, `provider_response.json`. Compile lại để biên nhận có `provider_finish_reasons`:

```bash
python aon_batch_text_review.py compile --out /private/old_wave
```

2. Tạo hàng đợi mới. Mặc định pilot gồm ba đoạn có prompt dài nhất, trung bình và ngắn nhất; chọn tay bằng `--pilot P001 P009`. `--then-queue` chép các wave chưa gửi của hàng đợi cũ vào sau:

```bash
python prepare_retry_queue.py prepare --run /private/old_wave \
 --reference-dir /repo/training/aung-thu-kha/references --out /private/retry \
 --then-queue /private/wave_queue.json --thinking-level MEDIUM --max-output-tokens 4096
```

Lệnh in ra plan SHA, token và USD dự phòng của từng wave để chủ dự án duyệt mức trần. Nó BLOCK nếu cấu hình mới không rộng hơn lần bị cắt, nếu đoạn pilot không phải đoạn MAX_TOKENS, hoặc nếu chữ trong packet mới khác bản đã gửi. Đoạn đã có kết quả hợp lệ không bị gửi lại; `held_spans` giữ nguyên. Phản hồi hỏng vì lý do khác (sai trích dẫn, sai schema) cần người xem, không đi đường này.

3. Chỉ sau khi được duyệt ngân sách: chạy `run_text_batch_waves.py` với `--queue /private/retry/queue.json --out /private/retry/run`, cùng `--thinking-level` và `--max-output-tokens` như bước 2. Runner gửi pilot rồi dừng. Mỗi wave sau cần một biên nhận duyệt riêng như mục trên. Nếu pilot lại bị cắt, runner dừng hẳn.

4. Gộp kết quả, chạy được ngay sau pilot và lặp lại sau mỗi wave:

```bash
python prepare_retry_queue.py merge --dir /private/retry
```

Trong manifest gộp, `repairs_plan_sha256` cho phép một wave thay **phản hồi không hợp lệ** của đúng wave cũ đó, khi SHA nguồn RAW/EN/VI trùng nhau. Kết quả hợp lệ không bao giờ bị thay. Chi phí của phản hồi hỏng vẫn nằm trong tổng; danh sách đoạn đã thay ở `superseded_invalid_responses`.
