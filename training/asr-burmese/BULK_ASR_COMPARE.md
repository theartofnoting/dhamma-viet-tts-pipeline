# Bulk TinyASR + Scribe comparison (reuse existing evidence)

This is the **compare/collect stage only**, after the existing scoped ASR
workflows. It does not load models, cut audio, call ElevenLabs/Gemini, retry
paid jobs, download input, edit RAW/drafts, or update the owner ledger.
Use the already-saved private Scribe JSON and TinyASR JSON receipts first.
Do not run an ASR again merely to populate this tool.

1. From your existing private clip/receipt manifest collect a row per unresolved
   target; give each a stable `target_locator` (the exact RAW offset/span or existing
   ledger locator), independent of spelling alternatives or job ID. Use the existing ASR receipts in the review folder; match original
   audio SHA, target locator, and the exact approved clip window. A previously
   owner-resolved target is a KEEP, not a new machine verification.
2. Copy the synthetic `bulk_asr_compare_manifest.example.json` to a restricted
   Drive folder **outside the checkout**, and populate all target-specific pins.
   Paths may be relative to the manifest; they must resolve outside the repo.
   Store the actual receipt files at those paths. Use the existing per-target
   ledger as the locator; record missing source/clip/receipt/target context as
   unresolved rather than inventing it. For the ordinary speech scope, set
   `scope_status: OWNER_APPROVED_ORDINARY_LECTURE` only when the owner has
   authorized that precise clip; put any scope/role/privacy/chant/rights HOLD in
   `holds`. Unapproved roles or missing context are blocked. Do not infer
   approval from an arbitrary provider file.
3. Pin `source_sha256` to the original source audio (not the RAW text).
   `clip_sha256` is the exact physical approved WAV SHA (same scheme as
   `review-clips/manifest.json`); `absolute_source_sec` is its original clock.
   Pin both actual receipt file SHA-256s. The known Scribe shape uses a nested
   receipt with source/clip SHA/model and clip-relative plus original word
   clocks; TinyASR supports the existing local word receipt/window list, and
   PR23 scoped notebook output. When a TinyASR receipt is RAW-scoped, also provide
   `raw_pin` with `source_range_utf16`, `raw_sha256`, and `source_sha256` (the
   exact RAW slice SHA). All three must match its receipt. A TinyASR decoded
   PCM SHA is not a WAV SHA.
4. Set `target.kind` to number, polarity, or term. Supply exact **left and
   right** bordering context and complete target words from the pinned
   review target, not a speculative new translation. `values` may list exact
   alternative spellings/counts for discrimination; both models still must
   independently return the SAME normalized value. Polarity requires an
   explicit cue within the target, never just absence of a negative.
   No fuzzy matching, phonetic substitution, canonical correction, or
   automatic conversion of a number word into a numeral. NFC/Unicode decimal
   digits and limited whitespace normalization only; punctuation and
   numeric delimiters are preserved. A decimal target adjoining other digits even
   across whitespace or punctuation is ambiguous (e.g. 20 within 120); pin the
   complete numeral/sequence instead. The exact matched target is mapped to word clocks in each transcript; these
   two intervals must overlap and their centers be within one second. If an
   existing clip does not contain context, the comparator records HOLD, not an
   excuse to rerun paid ASR.
5. Run through the actual local command, e.g. in your existing Colab session:

       python training/asr-burmese/compare_asr_receipts.py /private/manifest.json /private/review-output

   Results: immutable per-target JSON plus compiled CSV/JSON with reason,
   observed receipt pins, and separate statuses. Rerunning the same input
   reuses byte-identical outputs; missing receipts may arrive later and
   produce a new result without overwriting the older pending checkpoint.
   A changed receipt hash is HOLD; corrupted checkpoint is an explicit
   error. The CLI prints only status counts. All artifacts remain private.

## Outcomes

- `SCOPED_EXACT_CLIP_MACHINE_AGREEMENT`: same source and same explicitly
  pinned physical clip SHA and interval in both receipts, matching complete
  target and anchors, two distinct pinned ASR models, valid and overlapping
  target word clocks.
- `SCOPED_CONTEXTUAL_MACHINE_AGREEMENT_NOT_EXACT_CLIP`: original source SHA
  matches and Tiny's independently pinned contextual PCM window contains the
  Scribe clip. Only Tiny words fully inside the approved interval are tested.
  Exact context and target still must match; never claim exact audio bytes.
- `OWNER_RESOLUTION_KEEP`: a recorded owner decision; no inference or
  receipt read on this row. This is not model agreement.
- `HOLD`: mismatch, unresolved or duplicated target, inadequate anchors,
  bad clock or source/clip/receipt pin, missing receipt, unapproved scope,
  unsupported model or unclear evidence. A provider's zero-duration lexical
  word cannot support automatic agreement. Multiple containing Tiny windows
  require disambiguation; do not select the convenient one.

Machine agreement is evidence at the one bounded target only. It is **not**
human acoustic truth, speaker/role/rights clearance, training gold, final
translation acceptance, TTS readiness, or publication approval. The tool
never writes translations or changes an existing owner decision.

No actual project data, source identifiers, provider outputs, API keys,
private paths, or private result manifests belong in GitHub.

## Tests

The public synthetic CLI tests run through the repository's existing
`training/translation-burmese/flash_audio_review` unittest CI discovery.
They test number, polarity, term, source/clip/clock mismatches, missing
receipts, duplicate semantic scope despite changed alternatives, disjoint target word
clocks, nested privacy HOLD, unrelated RAW span, fused and separated Unicode
numeric boundary ambiguity, resume, contextual overlap,
and owner decisions.
These tests validate the comparator, not model accuracy or actual recordings.
