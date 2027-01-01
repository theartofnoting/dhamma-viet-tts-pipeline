/** Where the talk tools read and write inside dhamma_content, and the progress file kept there. */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { contentRepo } from "../books/shared/locations";
import type { DriveAudioEntry } from "./drive-folder";

export const DEFAULT_DRIVE_FOLDER_ID = "1Z2hI2Qz6ZDDCv7dPpwC75rn3CN9MnGjS";
const DRIVE_FOLDER_CODE = "01";
export const SERIES_NUMBER = "1"; // Folder 1 -> discourse numbers 1.001, 1.002, ..., 1.235
export const SERIES_FOLDER_NAME = "Aung Thu Kha";
export const DEFAULT_LINEAGE_DISPLAY = "Aung Thu Kha Tradition";
export const DEFAULT_SAYADAW_DISPLAY = "Ven. Thantitharra";

export const ROOT = contentRepo();
export const TEXT_OUT_DIR = path.join(ROOT, "public", "assets", "discourses", "text", SERIES_FOLDER_NAME);
export const CORRECTION_GUIDE_PATH = path.join(ROOT, "training", "gemini_burmese_correction_guide.md");
export const EXTRACTED_PALI_PATH = path.join(ROOT, "training", "extracted_pali_terms.json");
export const EXTRACTED_PALI_APP_PATH = path.join(ROOT, "src", "data", "paliExtracted.json");
export const PALI_GLOSSARY_PATH = path.join(ROOT, "src", "data", "paliGlossary.ts");
const ARCHIVE_JSON_PATH = path.join(ROOT, "public", "content", "archive.json");
/** Shared with the voice step in dhamma_content, which continues where the text is done. */
const STATE_PATH = path.join(ROOT, "training", "drive_pipeline_state.json");

/** Unfinished clips and batches, kept in this repository's folder and never committed. */
export const RESUME_ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), ".resume");
export const TMP_AUDIO_ROOT = path.join(os.tmpdir(), "dhamma_drive_audio");

export interface TalkPipelineState {
  number: string;
  fileId: string;
  originalTitle: string;
  fileStem: string;
  driveViewUrl: string;
  stages: {
    burmTxt: boolean;
    engTxt: boolean;
    vietTxt: boolean;
    paliTerms: boolean;
    engAudio: boolean;
    vietAudio: boolean;
  };
  completed: boolean;
  updatedAt: string;
  lastMessage?: string;
}

export interface PipelineStateFile {
  folderId: string;
  folderCode?: string;
  folderTitle?: string;
  seriesFolder: string;
  updatedAt: string;
  talks: Record<string, TalkPipelineState>;
}

export function loadState(folderId: string): PipelineStateFile {
  if (fs.existsSync(STATE_PATH)) {
    try {
      const parsed = JSON.parse(
        fs.readFileSync(STATE_PATH, "utf-8")
      ) as PipelineStateFile;
      if (parsed && typeof parsed.talks === "object") {
        return parsed;
      }
    } catch {
      // Rebuild cleanly if corrupt
    }
  }
  return {
    folderId,
    folderCode: DRIVE_FOLDER_CODE,
    folderTitle: "01 အထွေထွေ",
    seriesFolder: SERIES_FOLDER_NAME,
    updatedAt: new Date().toISOString(),
    talks: {},
  };
}

export function saveState(state: PipelineStateFile): void {
  state.updatedAt = new Date().toISOString();
  fs.mkdirSync(path.dirname(STATE_PATH), { recursive: true });
  const tmp = `${STATE_PATH}.tmp`;
  fs.writeFileSync(tmp, `${JSON.stringify(state, null, 2)}\n`, "utf-8");
  fs.renameSync(tmp, STATE_PATH);
}

function cleanDiscourseLineTitle(
  rawText: string,
  fallback: string
): string {
  const firstNonEmpty =
    rawText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .find((line) => line.length > 0 && !/^\[\d{1,2}:\d{2}(?::\d{2})?\]/.test(line)) ??
    "";
  const cleaned = firstNonEmpty
    .replace(/^(?:Số|So|No\.?|Talk|#)\s*/i, "")
    .replace(/^\(?\d+(?:\.\d+)?\)?[.\-:\s]*/, "")
    .trim();
  return cleaned || fallback;
}

/**
 * Registers or updates a Folder 1 discourse (e.g. `1.006`) inside `public/content/archive.json`
 * under `Aung Thu Kha Tradition` / `Ven. Thantitharra` so it displays and sorts immediately
 * alongside `3.001`–`3.012` without creating a duplicate teacher or lineage group.
 */
export function registerDiscourseMetaInArchive(
  entry: DriveAudioEntry,
  burmText: string,
  engText: string,
  vietText: string
): void {
  if (!fs.existsSync(ARCHIVE_JSON_PATH)) return;
  try {
    const raw = fs.readFileSync(ARCHIVE_JSON_PATH, "utf-8");
    const archive = JSON.parse(raw) as {
      version?: number;
      updatedAt?: string;
      discourseMeta?: Record<string, Record<string, unknown>>;
      [key: string]: unknown;
    };
    if (!archive || typeof archive !== "object") return;
    if (!archive.discourseMeta || typeof archive.discourseMeta !== "object") {
      archive.discourseMeta = {};
    }

    const dottedNumber = `${SERIES_NUMBER}.${entry.number}`;
    const canonicalId = `${SERIES_FOLDER_NAME}::${SERIES_FOLDER_NAME}::${dottedNumber}`;
    const fallbackMy = entry.originalTitle.replace(/^\(?\d+(?:\.\d+)?\)?\s*/, "").trim();
    const titleMy = cleanDiscourseLineTitle(burmText, fallbackMy || `Dhamma Talk ${dottedNumber}`);
    const titleEn = cleanDiscourseLineTitle(engText, `Dhamma Talk ${dottedNumber}`);
    const titleVi = cleanDiscourseLineTitle(vietText, `Bài Pháp Thoại ${dottedNumber}`);

    const existing = archive.discourseMeta[canonicalId] ?? {};
    const existingExternalAudio =
      existing.externalAudioUrls && typeof existing.externalAudioUrls === "object"
        ? (existing.externalAudioUrls as Record<string, string>)
        : {};
    const driveBurmeseStreamUrl = `https://drive.usercontent.google.com/download?id=${entry.fileId}&export=download&confirm=t`;

    archive.discourseMeta[canonicalId] = {
      ...existing,
      lineage: DEFAULT_LINEAGE_DISPLAY,
      sayadaw: DEFAULT_SAYADAW_DISPLAY,
      number: dottedNumber,
      slugTitle: titleEn || "Dhamma Talk",
      title: {
        vi: titleVi,
        en: titleEn,
        my: titleMy,
      },
      dateRaw: typeof existing.dateRaw === "string" ? existing.dateRaw : "",
      keywords: Array.isArray(existing.keywords) ? existing.keywords : [],
      externalAudioUrls: {
        ...existingExternalAudio,
        burm: driveBurmeseStreamUrl,
      },
    };
    archive.updatedAt = new Date().toISOString();

    const tmpPath = `${ARCHIVE_JSON_PATH}.tmp`;
    fs.writeFileSync(tmpPath, `${JSON.stringify(archive, null, 2)}\n`, "utf-8");
    fs.renameSync(tmpPath, ARCHIVE_JSON_PATH);
  } catch (err) {
    console.warn(
      `  [archive.json] Warning: could not update metadata for ${SERIES_NUMBER}.${entry.number}:`,
      err instanceof Error ? err.message : String(err)
    );
  }
}
