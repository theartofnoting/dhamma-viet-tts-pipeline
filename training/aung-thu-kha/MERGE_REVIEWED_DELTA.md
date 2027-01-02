# Compile a reviewed bilingual delta, never auto-merge model text

This is a text-only structural addition after PR26/PR28 evidence collection and **independent source/meaning review**. It reads exact RAW text, current EN/VI byte files and a separately authored private spec, validates the source/clip/receipt pins and creates one **new** candidate folder. No semantic approval, API, audio, Git, Sheets, source overwrite, TTS or publication. Reviewer must check exact current version, speaker and meaning first; the tool does not authenticate a reviewer, grant rights or interpret an uncertain numeral.

## Inputs (private, outside checkout)

- RAW UTF-8 exact byte file from canonical handover, its SHA, and explicit offset unit `UTF16` or `CODEPOINT` (never convert by guess).
- **Current approved/working version** EN and VI exact bytes, not an older full draft, zipped private candidate or Google Docs re-export without checking SHA. For ZIP, unpack only the two intended text member files into a new private folder.
- Independent reviewer receipt bytes pinned by SHA; owner scope reference, exact before/after EN and VI snippets; one stable target per exact RAW locator, not a new ID to retry. Preserve known HOLD ranges and spans. The spec must not be fabricated from an unreviewed model output.
- Existing Tiny and Scribe JSON receipts pinned by SHA and exact source audio/clip/time. `EXACT_SAME_WAV` means same SHA and interval; `CONTEXTUAL_REVIEWED` requires independently approved contextual PCM interval. If the clip's target locator differs from the RAW literal coordinate, require a separately reviewed mapping reference. No automatic audio/semantic agreement claim.
- C formats supported: exact `## C001 [a,b) — SHA`, bracket/bare C header with range and SHA, or actual decorative `C001 — Span …` + `ID: C001 | SPAN … | CHUNK_SHA256: …` pair. C source range + hash must match RAW slice. P format delegates to established `verify_exact_delta.py`. Unsupported headers or malformed markers block.

Synthetic spec shape (replace hashes with exact values from independently verified private files, paths relative to spec directory):

```json
{
  "approval": "INDEPENDENT_REVIEWED_EXACT_EDITS_ONLY",
  "owner_scope_ref": "private owner approval reference",
  "reviewer_id": "independent reviewer",
  "review_receipt": {"path":"review.txt","sha256":"<exact sha>"},
  "talk": "synthetic",
  "raw_sha256":"<exact raw file sha>",
  "raw_offset_unit":"CODEPOINT",
  "source_audio_sha256":"<original recording sha>",
  "allowed_spans":["C001"],
  "held_spans":["C002"],
  "held_raw_ranges":[[100,200]],
  "lanes":{
    "EN":{"before_sha256":"<EN before sha>","uncertainty_changes":{}},
    "VI":{"before_sha256":"<VI before sha>","uncertainty_changes":{}}
  },
  "edits":[{
    "span":"C001",
    "target_id":"synthetic-RAW9",
    "scope_status":"OWNER_APPROVED_ORDINARY_LECTURE",
    "holds":[],
    "raw_locator":{"span":[0,100],"span_sha256":"<exact raw slice sha>","literal_range":[9,12],"literal":"abc"},
    "evidence":{
      "mode":"EXACT_SAME_WAV","target_locator":"RAW9",
      "clip_sec":[100,108],"clip_sha256":"<exact wav sha>",
      "tiny":{"path":"tiny.json","sha256":"<receipt sha>"},
      "scribe":{"path":"scribe.json","sha256":"<receipt sha>"}
    },
    "EN":{"before":"old phrase","after":"new phrase"},
    "VI":{"before":"old phrase VI","after":"new phrase VI"}
  }]
}
```

Declare uncertainty marker changes exactly by span per lane, e.g. `"uncertainty_changes":{"C001":{"before":["[UNCERTAIN: old]"],"after":["[UNCERTAIN: revised]"]}}`; never reduce count, never alter original recitation marker. Optional `expected_after_sha256` per lane is checked if the reviewer independently pins it. For legacy clip locators, `evidence.reviewed_mapping_ref` records independent clip-to-RAW mapping (do not infer from time ratio).

## Execute (no network)

```sh
python training/aung-thu-kha/compile_reviewed_delta.py \
  /private/RAW.txt /private/current_EN.txt /private/current_VI.txt \
  /private/reviewed_spec.json /private/new_candidate_folder
```

Output is a **new** folder: EN_candidate.txt, VI_candidate.txt, receipt.json; status `PRIVATE_STRUCTURAL_CANDIDATE_PENDING_INDEPENDENT_READBACK`. Exit 2/BLOCK for stale SHA, missing evidence, wrong clock or source, unapproved/held scope, duplicate target, ambiguous/overlap edit, changed header/recitation, undeclared or removed UNC, existing output. No source/previous version writes. Re-run in a new folder for independent byte comparison or verify exact hashes/reverse against the review receipt, then explicitly accept as correct current version by owner/reviewer. Only after that, update private version/ledger links; no automatic TALK_REVIEW writes or Git/TTS. For old P-only candidate already produced, the prior verifier remains runnable: `python training/aung-thu-kha/verify_exact_delta.py before.txt candidate.txt spec.json > result.json` per lane.

Tests: `python -m unittest discover -s training/aung-thu-kha -p test_compile_reviewed_delta.py -v`. Structural tests do not attest model accuracy or source meaning.
