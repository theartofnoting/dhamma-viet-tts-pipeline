# Free pinned text screen (PR20 companion)

No audio, model, key, translation, or source-file write. A machine warning is not a proven error. The output is private, and must not be committed to Git.

Prepare an SHA-256-pinned CSV with columns `talk,EN_sha256,VI_sha256,spans`; alternatively `span_ids` (semicolon separated) gives an exact non-contiguous scope. Place exact draft pairs named `<talk>_Dhamma_Talk_eng.txt` and `<talk>_Dhamma_Talk_viet.txt` in a private directory. No data belongs in the repository.

```bash
python text_screen.py --pins /private/pins.csv --drafts /private/drafts --out /private/new-screen
python -m unittest discover -s . -p 'test_context_filter.py' -v
python -m unittest discover -s . -p 'test_text_screen.py' -v
```

The screen verifies every pair's exact byte hashes and scope, supports both [Pxxx EN]/[Pxxx END] and escaped legacy Pxxx headings, and names ambiguous text separately from recognized UNCERTAIN, spelling/quotation metadata and recitation lines. It never considers a successful screen as audio or semantic certification. It does not remove an ambiguous number, or treat a quotation as translated spoken content. A source or scope mismatch blocks that talk.

Outputs: summary.csv and review_queue.csv. Re-use `context_filter.py` on an earlier exact-offset queue; the input SHA and locator must match. All changes are proposed, not applied. For audio and paid operations use the original PR20 routes with explicit allowed audio ranges and owner approval; this companion is independent of the ticket dispatcher.
