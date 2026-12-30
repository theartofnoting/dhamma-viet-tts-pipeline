# AON Burmese ASR and translation benchmark — 30 Dec 2026

**Status:** small controlled pilot; aggregate results only, no source recordings, transcripts, datasets, predictions, model weights, or private links. No production-quality certification.

## Scope and metrics

- ASR: one 4:31 Burmese closing-recitation clip, identical audio for TinyASR original, NotebookLM and Gemini 3.8 Flash. No independently verified human reference. Pairwise normalized Unicode edit distance divided by the longer transcript length measures **disagreement**, not CER or WER.
- Translation: five fixed groups (17 indexed segments), same Burmese text; Burmese→English, Burmese→Vietnamese, and each workflow's own English→Vietnamese pivot. Prompting and glossary support differ across workflows; this is a workflow pilot, not an architecture-only controlled comparison.
- Four local candidates on free Colab T4; E4B FP16 was terminated during model loading (SIGKILL), then a distinctly labeled 4-bit NF4 recovery completed. Hosted models were run without additional paid API usage.

## ASR

| Comparison | Character disagreement |
|---|---:|
| TinyASR vs NotebookLM, full recording | 340/1016 = 33.46% |
| TinyASR vs NotebookLM, exclude only three group-response rounds | 298/973 = 30.63% |
| Gemini Flash vs NotebookLM | 246/1109 = 22.18% |
| TinyASR vs Gemini Flash | 316/1109 = 28.49% |

TinyASR omitted three collective response rounds; unchanged VAD tests gave observed speech-flag fractions of 0.5%, 10.7%, and 6.6% in those windows versus 73.3% in the final recognized response. This supports a segmentation/acoustics issue in addition to lexical Pāli issues; these are model flags, not human speech ground truth. Original audio must remain intact.

Separate 12-clip machine-assisted held-out test (68.91 s): TinyASR original CER 9.20% against provisional reference. On DEV, baseline 0.90% versus both checkpoints after 100/200 fine-tune updates 2.41%; keep the original. Neither candidate was promoted or tested on held-out TEST. The tiny dataset and reference limitations preclude a corpus-wide claim.

## Translation

| Workflow | Successful execution count | Findings (not accuracy percentages) |
|---|---:|---|
| NotebookLM | 3/3 routes | 17/17 IDs and 29/29 uncertainty markers per route; keeps key 9 and 31 counts; some terms/register and pivot wording need review. |
| Gemini 3.8 Flash | 3/3 routes | Same structural coverage; several direct Vietnamese phrases read naturally; some uncertain details and Pāli still need review. |
| NLLB-600M FP16 | 15/15 | Repetitive or nonsensical hallucinations and material omissions; not accepted. |
| Hy-MT2-1.8B FP16 | 15/15 | Incorrect doctrinal terminology, altered recitation terms, recipient and merit-sharing errors; not accepted. |
| Gemma E2B FP16 | 15/15 | Nine supramundane teachings became five worldly phenomena; 31 realms became three on English/pivot; not accepted. |
| Gemma E4B FP16 | 0/15 | Process terminated at loading (SIGKILL); no quality result. |
| Gemma E4B NF4 | 15/15 | Improved some numerical anchors; direct Vietnamese repetition ran to 1,170 occurrences of one term; polarity/recipient/Pāli issues; not accepted. |

**60/60 local outputs returned if counting the NF4 recovery instead of FP16 E4B (45 FP16 + 15 NF4); execution success does not mean quality acceptance.** Both hosted workflows are promising for complementary review, not automatically publishable.

## Local timing (T4, seconds)

Times are sum across five groups per route, excluding load; hosted batch times are not directly comparable.

| Model | Load | MY→EN | MY→VI | EN→VI |
|---|---:|---:|---:|---:|
| NLLB | 63.53 | 36.36 | 20.68 | 36.19 |
| Hy-MT2 | 110.65 | 40.13 | 51.03 | 50.51 |
| Gemma E2B | 276.14 | 40.57 | 61.16 | 58.39 |
| Gemma E4B NF4 | 81.43 | 62.92 | 205.84 | 70.23 |

## Practical plan

1. TinyASR original for free first-pass transcription and timestamps, not a sole authoritative source; identify skipped speech/recitation.
2. Companion NotebookLM and Gemini checks for problematic or missing passages; no new paid API use without existing budget authorization. Keep original audio intact.
3. Prefer direct Burmese→Vietnamese and Burmese→English; use pivot only as an additional check. Verify negation, numbers, roles, Pāli, omissions and recitation counts against audio. Do not publish unresolved material.
4. Before corpus-wide model ranking, evaluate larger representative, speaker-separated samples with independently verified Burmese references.

Only this aggregate report is saved in the repository. No raw data or result transcripts are committed.
