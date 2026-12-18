---
name: pali-burmese-dict-sync
description: Synchronize Burmese ASR corrections, Pāli glossary JSONs, and the CIT Voice Studio Pāli/Burmese Vietnamese phonetic CSV dictionary (`pali_viet_tts_dictionary.csv`) before running TTS or committing new transcripts.
---

# Skill: Pāli & Burmese Dictionary Synchronization

## When to Use
- Before every TTS synthesis batch (`local` or `Colab`).
- After every new discourse transcription/translation (`*_burm.txt`, `*_eng.txt`, `*_viet.txt`).
- Whenever a Pāli or Burmese proper noun produces `<en>` fallback tags in `sea-g2p` or sounds mispronounced.

## Procedure
1. **Sync CIT CSV from target `dhamma_content` transcripts**:
   ```bash
   python -m pipeline.sync_dict_from_content --content-repo ../dhamma_content --push-to-content
   ```
2. **If an unaccented Pāli/Burmese term triggers `<en>` fallback or sounds mispronounced**:
   - Open `dictionaries/build_pali_viet_dict.py`.
   - Add `(term, vietnamese_phonetics, False)` to `CURATED` using **pure Vietnamese syllables** (never leave non-Vietnamese `ya` for `Sayadaw` — use `Sa da đo`; keep Southern-clean `r`, `yô`/`yu`/`yăm`, and `di` for bare `gi` before `i`).
   - Verify dotted talk numbers (`Số 1.001`, `1.004`) normalize via `normalize_talk_numbers_for_tts()` in `pipeline/common.py` so TTS never reads them as thousands.
   - Re-run step 1.
3. **Update Burmese & Pāli JSONL/JSON SSOT inside `dhamma_content` after new talks**:
   - Append PII-free ASR pairs to `dhamma_content/training/burmese_corrections.jsonl`.
   - Append new Pāli flashcard terms to `dhamma_content/src/data/paliExtracted.json`.
   - Run `npm run dict:sync && npm run audit:site` inside `dhamma_content` to verify 0 field diffs across all parity gates.

## Hard Guardrails
- Never exceed `MAX_WORD_LEN = 64`, `MAX_READING_LEN = 200`, or `MAX_ENTRIES = 2000`.
- Keep CSV UTF-8 normalized (NFC) with UNIX LF line endings.
- Zero personal `@gmail.com` addresses in any correction entry or sample note.
