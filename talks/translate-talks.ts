#!/usr/bin/env tsx
/**
 * Writes the Burmese, English and Vietnamese text of a talk into a dhamma_content checkout,
 * one talk at a time. It makes no audio: dhamma_content does that with `npm run drive:voice`.
 *
 *   npm run translate -- --dry-run                 show the next talk; no key, no cost
 *   npm run translate                              the next talk without text
 *   npm run translate -- --start 30 --max-talks 2
 *
 * Needs ffmpeg and GEMINI_API_KEY. Stops cleanly at the daily quota and resumes next time.
 * Add --content-repo=<folder> when dhamma_content is not beside this repository.
 */
import "dotenv/config";
import fs from "node:fs";
import path from "node:path";
import { downloadDriveFile, listPublicDriveMp3s } from "./drive-folder";
import { isQuotaError } from "./gemini";
import { extractNewPaliTerms, loadWebsiteGlossary } from "./pali-terms";
import { transcribeBurmeseAudio } from "./transcribe";
import { translateBurmeseTranscript } from "./translate";
import {
  CORRECTION_GUIDE_PATH,
  DEFAULT_DRIVE_FOLDER_ID,
  loadState,
  registerDiscourseMetaInArchive,
  ROOT,
  saveState,
  TEXT_OUT_DIR,
  TMP_AUDIO_ROOT,
  type TalkPipelineState,
} from "./website-files";

function textIsDone(talk: TalkPipelineState | undefined): boolean {
  const s = talk?.stages;
  return Boolean(s?.burmTxt && s.engTxt && s.vietTxt && s.paliTerms);
}

function parseCliArgs(argv: string[]) {
  const getVal = (flag: string): string | undefined => {
    const idx = argv.indexOf(flag);
    return idx >= 0 && idx + 1 < argv.length ? argv[idx + 1] : undefined;
  };
  return {
    dryRun: argv.includes("--dry-run"),
    folderId: getVal("--folder-id") || DEFAULT_DRIVE_FOLDER_ID,
    startNum: Number(getVal("--start") || "1"),
    maxTalks: Number(getVal("--max-talks") || "1"),
  };
}

async function main(): Promise<void> {
  const opts = parseCliArgs(process.argv.slice(2));
  const allEntries = await listPublicDriveMp3s(opts.folderId);
  const state = loadState(opts.folderId);
  const pendingQueue = allEntries.filter(
    (e) => e.numericOrder >= opts.startNum && !textIsDone(state.talks[e.number])
  );
  const done = allEntries.filter((e) => textIsDone(state.talks[e.number])).length;
  console.log(`Talks in the Drive folder: ${allEntries.length}. Text done: ${done}. Waiting: ${pendingQueue.length}.`);
  if (pendingQueue.length === 0) return;

  if (opts.dryRun) {
    const next = pendingQueue[0];
    console.log(`Next: #${next.number} ${next.originalTitle}`);
    console.log(`Files: ${path.relative(ROOT, path.join(TEXT_OUT_DIR, next.fileStem))}_{burm,eng,viet}.txt`);
    console.log(`Correction guide: ${fs.existsSync(CORRECTION_GUIDE_PATH) ? "found" : "MISSING"}`);
    console.log(`Pāli terms already on the website: ${(await loadWebsiteGlossary()).length}`);
    return;
  }

  if (!process.env.GEMINI_API_KEY?.trim()) {
    throw new Error("GEMINI_API_KEY is required in the environment.");
  }

  for (const entry of pendingQueue.slice(0, opts.maxTalks)) {
    const burmPath = path.join(TEXT_OUT_DIR, `${entry.fileStem}_burm.txt`);
    const engPath = path.join(TEXT_OUT_DIR, `${entry.fileStem}_eng.txt`);
    const vietPath = path.join(TEXT_OUT_DIR, `${entry.fileStem}_viet.txt`);

    const talkState: TalkPipelineState = state.talks[entry.number] ?? {
      number: entry.number,
      fileId: entry.fileId,
      originalTitle: entry.originalTitle,
      fileStem: entry.fileStem,
      driveViewUrl: `https://drive.google.com/file/d/${entry.fileId}/view`,
      stages: {
        burmTxt: fs.existsSync(burmPath),
        engTxt: fs.existsSync(engPath),
        vietTxt: fs.existsSync(vietPath),
        paliTerms: false,
        engAudio: false,
        vietAudio: false,
      },
      completed: false,
      updatedAt: new Date().toISOString(),
    };
    state.talks[entry.number] = talkState;
    console.log(`\n=== #${entry.number} ${entry.originalTitle} ===`);

    try {
      // Stage 1: Download temp MP3 -> Transcribe Burmese (with ASR guide injected)
      if (!talkState.stages.burmTxt || !fs.existsSync(burmPath)) {
        const tmpMp3 = path.join(TMP_AUDIO_ROOT, `${entry.number}.mp3`);
        console.log("  [1/4] Downloading original Burmese MP3 to /tmp (not committed to git)...");
        await downloadDriveFile(entry.fileId, tmpMp3);
        console.log("  [1/4] Transcribing Burmese with Sayadaw ASR correction guide...");
        const burmText = await transcribeBurmeseAudio(tmpMp3, entry);
        fs.mkdirSync(TEXT_OUT_DIR, { recursive: true });
        fs.writeFileSync(burmPath, burmText, "utf-8");
        fs.rmSync(tmpMp3, { force: true });
        talkState.stages.burmTxt = true;
        talkState.lastMessage = "Burmese transcription saved.";
        saveState(state);
      }

      const burmText = fs.readFileSync(burmPath, "utf-8");

      // Stage 2: Translate Burmese -> English
      if (!talkState.stages.engTxt || !fs.existsSync(engPath)) {
        console.log("  [2/4] Translating Burmese -> English (batched 1-to-1 verbatim)...");
        const engText = await translateBurmeseTranscript(entry, burmText, "eng");
        fs.writeFileSync(engPath, engText, "utf-8");
        talkState.stages.engTxt = true;
        talkState.lastMessage = "English translation saved.";
        saveState(state);
      }

      const engText = fs.readFileSync(engPath, "utf-8");

      // Stage 3: Translate Burmese + English -> Vietnamese
      if (!talkState.stages.vietTxt || !fs.existsSync(vietPath)) {
        console.log("  [3/4] Translating Burmese -> Vietnamese (batched 1-to-1 verbatim)...");
        const vietText = await translateBurmeseTranscript(
          entry,
          burmText,
          "viet",
          engText
        );
        fs.writeFileSync(vietPath, vietText, "utf-8");
        talkState.stages.vietTxt = true;
        talkState.lastMessage = "Vietnamese translation saved.";
        saveState(state);
      }

      const vietText = fs.readFileSync(vietPath, "utf-8");

      // Register / sync Folder 1 metadata (1.001..1.235) into public/content/archive.json
      registerDiscourseMetaInArchive(entry, burmText, engText, vietText);

      // Stage 4: Extract new Pāli flashcard terms
      if (!talkState.stages.paliTerms) {
        console.log("  [4/4] Extracting new Pāli terms for flashcards...");
        const added = await extractNewPaliTerms(entry, burmText, engText, vietText);
        talkState.stages.paliTerms = true;
        talkState.lastMessage = `Extracted ${added} new Pāli flashcard terms.`;
        saveState(state);
      }
      console.log(`  Text of #${entry.number} is done. Review it before publishing.`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      talkState.lastMessage = `Paused with error: ${msg.slice(0, 200)}`;
      saveState(state);
      if (isQuotaError(err)) {
        console.log(`Gemini quota reached on #${entry.number}. Progress is saved; run again later.`);
        return;
      }
      throw err;
    }
  }
}

main().catch((err) => {
  console.error("Error:", err instanceof Error ? err.message : err);
  process.exit(1);
});
