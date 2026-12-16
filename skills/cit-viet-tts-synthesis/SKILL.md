---
name: cit-viet-tts-synthesis
description: Run offline zero-API-cost Vietnamese Dhamma TTS synthesis using Cuongyd196/cit-voice-studio (v3turbo fp32, voice Thái Sơn) with sentence-safe chunking, SHA-256 WAV caching, and acoustic retries for both CPU laptops and Google Colab GPUs.
---

# Skill: CIT Voice Studio Vietnamese TTS Synthesis

## When to Use
- Synthesizing short talks, Pāli-dense excerpts, or full 60–90 minute Dhamma discourses from `*_viet.txt` transcripts.

## Core Strategy (Anti-Truncation / Anti-Babble)
- **Never truncate long talks**: split paragraphs over `240` chars at sentence boundaries (`. ! ? …`), then `, ; :`, then spaces (`pipeline.common.split_paragraph_for_tts`).
- **Dictionary + G2P gate first**: run with `--validate-only` before GPU/CPU synthesis so `leftover_pali == 0` and `en_spans == 0`.
- **SHA-256 WAV cache**: store each synthesized chunk under `--cache-dir/<talk_id>/chunk_<sha256>.wav` so crashes/disconnects resume seamlessly.
- **Acoustic retry guard**: enforce `peak >= 0.015`, `rms >= 0.0025`, `max_internal_gap_sec <= 2.5s`, plus duration upper/lower bounds (`3` attempts, temperatures `0.75 -> 0.65 -> 0.55`).
- **Voice & precision standard**: always use `v3turbo`, `--precision fp32`, `--voice "Thái Sơn"`, onset trim `threshold=0.0005` + `80 ms` pad, `200 ms` sentence gaps, `500 ms` paragraph gaps, `loudnorm=I=-16:TP=-1.5:LRA=11`, `64 kbps` mono `24 kHz` MP3.

## Commands
- **Validate text & dictionary coverage**:
  ```bash
  python -m pipeline.cit_tts_engine --content-repo ../dhamma_content --talks 1.001,1.002,1.004 --validate-only
  ```
- **Run sample excerpt**:
  ```bash
  python -m pipeline.cit_tts_engine --content-repo ../dhamma_content --talks 1.001 --segments 0,82-88 --output outputs/1.001_sample.mp3
  ```
- **Run full sequential batch (skipping already completed talks unless `--force`)**:
  ```bash
  python -m pipeline.cit_tts_engine --content-repo ../dhamma_content --talks pending --cache-dir .tts_cache --output-dir outputs
  ```
