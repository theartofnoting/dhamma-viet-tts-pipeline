---
name: github-drive-publish
description: Publish verified Vietnamese MP3s to theartofnoting/dhamma_content via Google Drive public link metadata (for long talks) or direct repo asset placement (only <= 5 MB and < 750 MB total public/assets budget), always on a feature branch via Pull Request.
---

# Skill: GitHub & Google Drive Audio Publishing

## Routing Decision
- **Long talks (`> 5 MB`, e.g., 60–90 minute discourses)**:
  1. Upload QA-verified MP3 to Google Drive (shared as **Anyone with the link — Viewer**) to get `<FILE_ID>`.
  2. Run `pipeline.publish_to_github --mode drive --drive-file-id <FILE_ID> --create-pr`:
     - Verifies HTTP `200` on `https://drive.usercontent.google.com/download?id=<FILE_ID>&export=download&confirm=t`.
     - Updates `externalAudioUrls.viet` in `public/content/archive.json`.
     - Removes any superseded local sample MP3 inside `public/assets/discourses/audio/Aung Thu Kha/1_viet/<stem>_viet.mp3` (because `catalog.ts` prioritizes repo files over `externalAudioUrls`).
     - Marks `stages.vietAudio = true` in `training/drive_pipeline_state.json` (or `drive_folder_02_state.json`).
- **Short talks (`<= 5 MB`)**:
  - Run `pipeline.publish_to_github --mode repo --create-pr`:
    - Calculates projected `public/assets/` byte total and **aborts** if projected size reaches `750 MB`.
    - Copies MP3 to `public/assets/discourses/audio/Aung Thu Kha/<series>_viet/` and marks `vietAudio = true`.

## Hard Guardrails
- Zero `@gmail.com` leaks anywhere in JSON, commit messages, or PR descriptions (ADR-009).
- Never push directly to `main`; always create a feature branch + Pull Request so GitHub Actions `npm run verify` runs before deploy.
