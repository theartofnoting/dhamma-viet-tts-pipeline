/** Step 1: Burmese audio to Burmese text, in 5-minute clips that can be resumed. */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import type { DriveAudioEntry } from "./drive-folder";
import { callWithRateLimitRetry, gemini, loadCorrectionGuide, runWithConcurrency, stripCodeFences } from "./gemini";
import { RESUME_ROOT, TMP_AUDIO_ROOT } from "./website-files";

const TRANSCRIBE_RESUME_ROOT = path.join(RESUME_ROOT, "transcribe");
const TRANSCRIBE_CHUNK_SECONDS = 300; // 5-minute chunks ensure fast 100% verbatim output with zero summarization

function probeAudioDurationSeconds(filePath: string): number {
  try {
    const out = execFileSync(
      "ffprobe",
      [
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        filePath,
      ],
      { encoding: "utf-8", stdio: ["ignore", "pipe", "pipe"] }
    ).trim();
    const val = Number(out);
    return Number.isFinite(val) && val > 0 ? val : TRANSCRIBE_CHUNK_SECONDS;
  } catch {
    return TRANSCRIBE_CHUNK_SECONDS;
  }
}

function splitMp3ForTranscription(
  mp3Path: string,
  chunkDir: string,
  segmentSeconds = TRANSCRIBE_CHUNK_SECONDS
): string[] {
  fs.mkdirSync(chunkDir, { recursive: true });
  const existing = fs
    .readdirSync(chunkDir)
    .filter((f) => f.endsWith(".mp3"))
    .sort()
    .map((f) => path.join(chunkDir, f));
  if (existing.length > 0) return existing;

  const outPattern = path.join(chunkDir, "part_%03d.mp3");
  execFileSync(
    "ffmpeg",
    [
      "-y",
      "-hide_banner",
      "-loglevel",
      "error",
      "-i",
      mp3Path,
      "-f",
      "segment",
      "-segment_time",
      String(segmentSeconds),
      "-ac",
      "1",
      "-ar",
      "16000",
      "-b:a",
      "32k",
      outPattern,
    ],
    { stdio: "pipe" }
  );
  return fs
    .readdirSync(chunkDir)
    .filter((f) => f.endsWith(".mp3"))
    .sort()
    .map((f) => path.join(chunkDir, f));
}

function formatOffsetTimestamp(totalSeconds: number): string {
  const mins = Math.floor(totalSeconds / 60);
  const secs = Math.floor(totalSeconds % 60);
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export async function transcribeBurmeseAudio(
  mp3Path: string,
  entry: DriveAudioEntry
): Promise<string> {
  const guide = loadCorrectionGuide();
  const chunkDir = path.join(TMP_AUDIO_ROOT, `chunks_${entry.number}`);
  const resumeDir = path.join(TRANSCRIBE_RESUME_ROOT, entry.number);
  fs.mkdirSync(resumeDir, { recursive: true });

  const parts = splitMp3ForTranscription(
    mp3Path,
    chunkDir,
    TRANSCRIBE_CHUNK_SECONDS
  );

  // Precompute exact cumulative offsets so chunks can be transcribed concurrently in order
  let cumulativeOffsetSec = 0;
  const partMeta = parts.map((filePath, idx) => {
    const duration = probeAudioDurationSeconds(filePath);
    const offsetSec = Math.round(cumulativeOffsetSec);
    cumulativeOffsetSec += duration;
    return { filePath, idx, duration, offsetSec };
  });

  console.log(
    `        Split Burmese audio into ${parts.length} × ${Math.round(TRANSCRIBE_CHUNK_SECONDS / 60)}-min chunks (concurrency 3) for 100% verbatim transcription.`
  );

  const orderedChunks = await runWithConcurrency(
    partMeta,
    3,
    async ({ filePath, idx, duration, offsetSec }) => {
      const resumeFile = path.join(
        resumeDir,
        `part_${String(idx).padStart(3, "0")}.txt`
      );

      if (fs.existsSync(resumeFile) && fs.statSync(resumeFile).size > 40) {
        const cached = fs.readFileSync(resumeFile, "utf-8").trim();
        console.log(
          `        [Chunk ${idx + 1}/${parts.length}] Resumed cached verbatim Burmese (${cached.split("\n").filter(Boolean).length} lines).`
        );
        return cached;
      }

      const audioBase64 = fs.readFileSync(filePath).toString("base64");
      const prompt = [
        `You are a native Myanmar Theravāda Vipassanā transcriptionist (Mahāsi / Aung Thu Kha lineage).`,
        `TASK: Transcribe EVERY SINGLE SPOKEN WORD of this Burmese audio clip into pure, standard Myanmar Unicode script.`,
        `STRICT VERBATIM RULES:`,
        `- 100% WORD-FOR-WORD VERBATIM transcription. NEVER summarize, NEVER condense, NEVER paraphrase, and NEVER skip repetitions, stories, Pāli chanting, or examples.`,
        `- Use ONLY valid Myanmar Unicode characters (plus standard punctuation like ။ ၊). NEVER output Thai characters or Latin gibberish.`,
        `- Break the speech into short natural paragraphs every 25–45 seconds (2–5 sentences per paragraph).`,
        `- Prefix EVERY SINGLE paragraph with its clip-relative timestamp [MM:SS] starting from [00:00] up to [${formatOffsetTimestamp(duration)}].`,
        `- Put each timestamped paragraph on its own single line (no hard line wraps inside a paragraph).`,
        `- Output ONLY the Burmese Unicode transcript lines — NO English commentary, NO headers, NO markdown fences.`,
        guide
          ? `\nMANDATORY BURMESE & PĀLI SPELLING CORRECTION GUIDE (from Sayadaw proofreading):\n${guide}`
          : "",
      ]
        .filter(Boolean)
        .join("\n");

      const res = await callWithRateLimitRetry(
        `Transcribe chunk ${idx + 1}/${parts.length}`,
        (model) =>
          gemini().interactions.create({
            model,
            input: [
              { type: "text", text: prompt },
              { type: "audio", data: audioBase64, mime_type: "audio/mpeg" },
            ],
            generation_config: { thinking_level: "low" },
            store: false,
          })
      );
      const partText = stripCodeFences(res.output_text ?? "");

      if (!partText) {
        throw new Error(
          `Empty Burmese transcription for talk ${entry.number} part ${idx + 1}.`
        );
      }

      const shiftedRaw = partText
        .replace(/\s+(?=\[\d{1,2}:\d{2}\])/g, "\n")
        .replace(
          /\[(\d{1,2}):(\d{2})\]/g,
          (_match, mm: string, ss: string) => {
            const localSec = Number(mm) * 60 + Number(ss);
            return `[${formatOffsetTimestamp(offsetSec + localSec)}]`;
          }
        );

      const rawLines = shiftedRaw
        .split(/\n+/)
        .map((l) => l.trim())
        .filter(Boolean);

      const mergedLines: string[] = [];
      for (const line of rawLines) {
        const m = line.match(/^(\[\d{1,3}:\d{2}\])\s*(.*)$/);
        if (!m) {
          if (mergedLines.length > 0) {
            mergedLines[mergedLines.length - 1] += ` ${line}`;
          } else {
            mergedLines.push(`[${formatOffsetTimestamp(offsetSec)}] ${line}`);
          }
          continue;
        }
        const [, ts, body] = m;
        if (!body) continue;
        const prev = mergedLines[mergedLines.length - 1];
        if (prev && prev.length < 180) {
          mergedLines[mergedLines.length - 1] = `${prev} ${body}`;
        } else {
          mergedLines.push(`${ts} ${body}`);
        }
      }
      const adjusted = mergedLines.join("\n");

      fs.writeFileSync(resumeFile, `${adjusted}\n`, "utf-8");
      console.log(
        `        [Chunk ${idx + 1}/${parts.length}] Transcribed ${adjusted.split("\n").length} verbatim paragraphs (${adjusted.length} chars, offset ${formatOffsetTimestamp(offsetSec)}).`
      );
      return adjusted;
    }
  );

  const transcriptBlocks: string[] = [entry.originalTitle, ...orderedChunks];
  fs.rmSync(chunkDir, { recursive: true, force: true });
  fs.rmSync(resumeDir, { recursive: true, force: true });
  return `${transcriptBlocks.join("\n")}\n`;
}
