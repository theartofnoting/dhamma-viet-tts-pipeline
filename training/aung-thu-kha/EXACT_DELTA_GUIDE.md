# Exact-delta verifier (text QA gate)

Use after the source reviewer has accepted **specific** EN or VI changes, before
integration with the existing translation QA flow. Run once per language. This is
an optional strict structural checkpoint, not a translation model or replacement
for the independent linguistic reviewer, source mapping, or audio/TTS gates.

## Input

Three **private** files kept outside the public repository:

1. `before.txt` — pinned pre-change bytes.
2. `candidate.txt` — candidate produced by applying only the reviewed edits.
3. `spec.json` — independent review's exact hash pins, permitted/held span IDs,
   specific before/after strings and exact uncertainty-marker declarations.

Calculate SHA-256 on exact bytes without changing newline or encoding, for example:
`python -c "import hashlib,pathlib; print(hashlib.sha256(pathlib.Path('before.txt').read_bytes()).hexdigest())"`.
The spec must be derived from the independent acceptance receipt, not from a
candidate that self-certifies; the owner must supply the true HOLD list. Never
omit known held IDs. A hash alone does not establish authoritative source.

Synthetic example (replace placeholders with exact 64-character SHA-256):

```json
{
  "before_sha256": "<before file SHA-256>",
  "after_sha256": "<candidate file SHA-256>",
  "allowed_spans": ["P001"],
  "held_spans": ["P002"],
  "edits": [
    {"span": "P001", "before": "old phrase", "after": "new phrase"}
  ]
}
```

For approved edits/additions to an uncertainty annotation, include
`uncertainty_changes` keyed by span, with full exact ordered before/after marker
lists for that span (including unchanged markers):

```json
"uncertainty_changes": {
  "P001": {
    "before": ["[UNCERTAIN: unclear]"],
    "after": ["[UNCERTAIN: precise wording unavailable]"]
  }
}
```

A marker addition requires the same declaration with the new exact marker in
its correct position in the ordered list. Decreasing uncertainty-marker count
is blocked even if declared. Existing recitation annotation strings may not be
changed. Record why each declared change is acceptable in the private
independent review. Numeric wording and meaning must still be assessed by that
reviewer; this verifier checks exact approved changes, not meaning.

## Run

```sh
python verify_exact_delta.py before.txt candidate.txt spec.json > result.json
python -m unittest -v test_verify_exact_delta.py
```

Exit 0 means `PASS_STRUCTURAL_DELTA_ONLY`; exit 1 means `BLOCK` with reason.
A PASS proves exact SHA pins, unique nonoverlapping edits in explicitly allowed
spans, no changes outside those exact edits, exact reverse replay, unchanged
span layout/order and written recitation annotations, and explicit uncertainty
changes. It does not prove correct Burmese/English/Vietnamese semantics,
authentic source, whole-talk coverage, recitation sound, actual speaker identity,
timecodes, publication rights, public-release readiness, or TTS readiness.
Keep both language results and independent source/QC receipt in private handoff;
do not put review or source data in the repo.

## Supported formats and limits

UTF-8 exact bytes; one file per language; line-delimited `[P001 EN]` (or
`[P001 VI]`) / `[P001 END]`, or escaped consecutive `\[P001\]` headings with
bodies extending to next heading/end of file. Mixed layouts, duplicated IDs,
unmatched endings and unexpected P-prefixed heading syntax fail closed.
Bracketed `[UNCERTAIN: ...]` and `[ORIGINAL RECITATION ...]` (including escaped
brackets) are supported; incompatible/malformed annotations fail closed, rather
than guessing. Each before and after must be unique within its span, so
ambiguous reverse replay or overlapping changes block even if a human might
disambiguate them. Split or refine reviewed edits rather than bypassing the gate.
The exact verifier does not automatically choose a candidate, resolve HOLD,
create hashes for untrusted source documents, or contact a third party.
