---
name: audio-quality-audit
description: Audit synthesized MP3 files via ffprobe, ffmpeg volumedetect loudness stats, text-to-duration sanity ratios, and 30-second start/middle/end spot-check clip extraction (zero AI token cost).
---

# Skill: Automated & Spot-Check Audio Quality Audit

## When to Use
- Immediately after synthesizing any MP3 deliverable (`local` or `Colab`), before using the file anywhere else. This repository never publishes audio to the website (see `dhamma_content` `docs/MAKE_VOICES.md`).

## Checks Executed (`pipeline.qa_audio`)
1. **Container & Stream Check (`ffprobe`)**:
   - Codec must be `mp3`, `channels == 1`, `sample_rate == 24000`, non-zero duration & file size.
2. **Loudness Check (`ffmpeg -af volumedetect`)**:
   - `mean_volume` within `-24 dB` to `-12 dB`, `max_volume <= 0 dB` (catches dead silence or clipping).
3. **Anti-Truncation / Anti-Loop Ratio Check** (when `--text` transcript is provided):
   - Compares audio seconds against total normalized character count to flag silent drops or runaway loops.
4. **Spot-Check Listening Clips**:
   - Extracts three 30-second MP3 clips (`start`, `middle`, `end`) for fast human listening verification (or inline Colab `Audio` playback) in ~90 seconds without re-listening to an entire 90-minute talk.

## Command
```bash
python -m pipeline.qa_audio outputs/1.001_Dhamma_Talk_viet.mp3 \
  --text ../dhamma_content/public/assets/discourses/text/Aung\ Thu\ Kha/1.001_Dhamma_Talk_viet.txt \
  --extract-clips preview_clips/1.001
```
