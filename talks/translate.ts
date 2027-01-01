/** Steps 2 and 3: Burmese text to English, then to Vietnamese with the English as reference. */
import fs from "node:fs";
import path from "node:path";
import { translateCheckedBatch } from "./checked-batch";
import type { DriveAudioEntry } from "./drive-folder";
import { callWithRateLimitRetry, gemini, loadCorrectionGuide, runWithConcurrency, stripCodeFences } from "./gemini";
import { splitTranscriptBlocks } from "./transcript-blocks";
import { paragraphMismatch } from "./transcript-check";
import { RESUME_ROOT, SERIES_NUMBER } from "./website-files";

const TRANSLATE_RESUME_ROOT = path.join(RESUME_ROOT, "translate");
const TRANSLATE_BATCH_SIZE = 16; // 16 paragraphs per call prevents LLM truncation/dropping

export async function translateBurmeseTranscript(
  entry: DriveAudioEntry,
  burmText: string,
  target: "eng" | "viet",
  engReference?: string
): Promise<string> {
  const burmParsed = splitTranscriptBlocks(burmText);
  const engParsed = engReference ? splitTranscriptBlocks(engReference) : null;
  if (burmParsed.paragraphs.length === 0) {
    throw new Error(`Talk ${entry.number} has no Burmese paragraphs to translate.`);
  }
  // The reference is cut into batches by position, so it must line up before anything is sent.
  const referenceProblem = engParsed && paragraphMismatch(burmParsed.paragraphs, engParsed.paragraphs);
  if (referenceProblem) {
    throw new Error(
      `English reference of talk ${entry.number} does not match the Burmese: ${referenceProblem}. Delete its _eng.txt to translate it again.`
    );
  }
  const resumeDir = path.join(TRANSLATE_RESUME_ROOT, `${entry.number}_${target}`);
  fs.mkdirSync(resumeDir, { recursive: true });

  const dottedNumber = `${SERIES_NUMBER}.${entry.number}`;
  const titleInstruction =
    target === "eng"
      ? `Translate this Burmese Theravāda Dhamma talk title into a concise, dignified English title (one line only, preserve the talk number prefix "${dottedNumber}. ...", no markdown, no quotes).`
      : `Dịch tiêu đề bài pháp thoại tiếng Miến sau sang tiếng Việt trang nghiêm, tự nhiên (chỉ 1 dòng duy nhất, giữ mã số bài "Số ${dottedNumber}. ...", không thêm markdown hay dấu ngoặc kép).`;

  const titleResumeFile = path.join(resumeDir, "title.txt");
  let translatedTitle = "";
  if (fs.existsSync(titleResumeFile) && fs.statSync(titleResumeFile).size > 2) {
    translatedTitle = fs.readFileSync(titleResumeFile, "utf-8").trim();
  } else {
    const titleInput = engParsed?.titleLine
      ? `BURMESE TITLE: ${burmParsed.titleLine || entry.originalTitle}\nENGLISH TITLE: ${engParsed.titleLine}`
      : burmParsed.titleLine || entry.originalTitle;
    const titleRes = await callWithRateLimitRetry(`Title ${target}`, (model) =>
      gemini().interactions.create({
        model,
        system_instruction: titleInstruction,
        input: titleInput,
        generation_config: { thinking_level: "low" },
        store: false,
      })
    );
    translatedTitle = stripCodeFences(titleRes.output_text ?? "")
      .split(/\n+/)[0]
      ?.trim() || entry.originalTitle;
    fs.writeFileSync(titleResumeFile, `${translatedTitle}\n`, "utf-8");
  }

  const guide = loadCorrectionGuide();
  const batchInstruction =
    target === "eng"
      ? `You are an expert Theravāda Vipassanā Dhamma translator (Mahāsi / Aung Thu Kha tradition). Translate the following Burmese Dhamma transcript batch into calm, clear, 100% faithful English.
STRICT RULES:
- Translate EVERY SINGLE [MM:SS] paragraph completely and faithfully (1-to-1). NEVER summarize, NEVER shorten, NEVER merge, and NEVER drop any paragraph.
- Keep the EXACT SAME [MM:SS] timestamp at the start of every matching paragraph, one paragraph per line.
- Use accurate Pāli diacritics where appropriate (Satipaṭṭhāna, Vipassanā, Nibbāna, saṃsāra, saṅkhāra, anicca, dukkha, anattā, yoniso manasikāra, sīla, samādhi, paññā).
- NEVER insert meta-comments, apologies, or alignment explanations (e.g., no "[Note: ...]" or "[Sorry, ...]").
- Output ONLY the translated timestamped lines — no headers, no commentary, no markdown fences.${
          guide
            ? `\n\nMANDATORY BURMESE DHAMMA CORRECTION & TRANSLATION RULES:\n${guide}`
            : ""
        }`
      : `Bạn là dịch giả chuyên sâu về Pháp hành Thiền Tứ Niệm Xứ (truyền thống Mahāsi / Aung Thu Kha). Hãy dịch trọn vẹn đoạn pháp thoại tiếng Miến sau sang tiếng Việt trang nghiêm, rõ ràng, tự nhiên, chuẩn thuật ngữ Phật học Nguyên thủy (Theravāda).
QUY TẮC NGHIÊM NGẶT:
- Dịch ĐẦY ĐỦ, TRUNG THỰC 100% TỪNG ĐOẠN [MM:SS] theo đúng tỷ lệ 1-1. TUYỆT ĐỐI KHÔNG tóm tắt, KHÔNG rút gọn, KHÔNG gộp đoạn và KHÔNG bỏ sót bất kỳ câu nào.
- Giữ nguyên CHÍNH XÁC từng mốc thời gian [MM:SS] đầu mỗi dòng khớp với bản gốc, mỗi đoạn trên 1 dòng.
- Dùng thuật ngữ Pāli có dấu phụ chuẩn xác khi cần thiết (Satipaṭṭhāna, Vipassanā, Nibbāna, saṃsāra, sīla, samādhi, paññā, anicca, dukkha, anattā...).
- TUYỆT ĐỐI KHÔNG chèn lời xin lỗi, ghi chú căn dòng hay lời bình của người dịch (ví dụ KHÔNG viết "[Xin lỗi, đoạn ...]").
- Chỉ xuất các dòng văn bản đã dịch có mốc [MM:SS], không thêm tiêu đề, lời bình hay markdown.${
          guide
            ? `\n\nQUY TẮC SỬA LỖI TIẾNG MIẾN & DỊCH THUẬT BẮT BUỘC (PHẢI TUÂN THỦ):\n${guide}`
            : ""
        }`;

  const totalParagraphs = burmParsed.paragraphs.length;
  const totalBatches = Math.ceil(totalParagraphs / TRANSLATE_BATCH_SIZE);
  const batchIndices = Array.from({ length: totalBatches }, (_, idx) => idx);
  const orderedBatches = await runWithConcurrency(
    batchIndices,
    3,
    async (b) => {
      const start = b * TRANSLATE_BATCH_SIZE;
      const end = Math.min(totalParagraphs, start + TRANSLATE_BATCH_SIZE);
      const burmBatch = burmParsed.paragraphs.slice(start, end);
      const engBatch = engParsed
        ? engParsed.paragraphs.slice(start, end)
        : undefined;

      const batchFile = path.join(
        resumeDir,
        `batch_${String(b).padStart(3, "0")}.txt`
      );

      const inputBody =
        engBatch && engBatch.length > 0
          ? `BURMESE ORIGINAL (${burmBatch.length} paragraphs):\n${burmBatch.join("\n")}\n\nENGLISH REFERENCE (${engBatch.length} paragraphs):\n${engBatch.join("\n")}`
          : `BURMESE ORIGINAL (${burmBatch.length} paragraphs):\n${burmBatch.join("\n")}`;

      const burmBatchLen = burmBatch.join("\n").length;
      const maxExpectedLen = Math.max(9000, burmBatchLen * 4);
      return translateCheckedBatch({
        label: `${target.toUpperCase()} Batch ${b + 1}/${totalBatches}`,
        source: burmBatch,
        cacheFile: batchFile,
        maxChars: maxExpectedLen,
        attempts: 2,
        generate: async () => {
          const interaction = await callWithRateLimitRetry(
            `${target.toUpperCase()} batch ${b + 1}/${totalBatches}`,
            (model) =>
              gemini().interactions.create({
                model,
                system_instruction: batchInstruction,
                input: inputBody,
                generation_config: { thinking_level: "low" },
                store: false,
              })
          );
          return stripCodeFences(interaction.output_text ?? "");
        },
      });
    }
  );

  const translatedBlocks: string[] = [translatedTitle, ...orderedBatches];
  fs.rmSync(resumeDir, { recursive: true, force: true });
  return `${translatedBlocks.join("\n")}\n`;
}
