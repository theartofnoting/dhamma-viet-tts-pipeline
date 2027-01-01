/** Step 4: new Pāli terms of a talk, for the flashcards on the website. */
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import type { DriveAudioEntry } from "./drive-folder";
import { callWithRateLimitRetry, gemini, loadCorrectionGuide, stripCodeFences } from "./gemini";
import { EXTRACTED_PALI_APP_PATH, EXTRACTED_PALI_PATH, PALI_GLOSSARY_PATH, SERIES_NUMBER } from "./website-files";

/** Same shape as `PaliTerm` in dhamma_content `src/data/paliGlossary.ts`. */
type PaliCategory = "foundation" | "insight" | "virtue" | "mind" | "path";
interface PaliTerm {
  id: string;
  pali: string;
  burmese: string;
  englishTerm: string;
  vietnameseTerm: string;
  phoneticEn: string;
  phoneticVi: string;
  phoneticMy: string;
  category: PaliCategory;
  meaning: { vi: string; en: string; my: string };
  practiceNote: { vi: string; en: string; my: string };
  patterns: string[];
}

interface ExtractedPaliCandidate {
  id: string;
  pali: string;
  burmese: string;
  englishTerm: string;
  vietnameseTerm: string;
  phoneticEn: string;
  phoneticVi: string;
  phoneticMy: string;
  meaningEn: string;
  meaningVi: string;
  meaningMy: string;
  sourceTalk: string;
}

/** Terms the website already has, read from its own source file. */
export async function loadWebsiteGlossary(): Promise<Array<{ id: string }>> {
  const module = (await import(pathToFileURL(PALI_GLOSSARY_PATH).href)) as { PALI_GLOSSARY: Array<{ id: string }> };
  return module.PALI_GLOSSARY;
}

function sampleAcrossFullText(text: string, maxChars = 9000): string {
  if (text.length <= maxChars) return text;
  const third = Math.floor(maxChars / 3);
  const midStart = Math.floor((text.length - third) / 2);
  return [
    text.slice(0, third),
    text.slice(midStart, midStart + third),
    text.slice(-third),
  ].join("\n...\n");
}

export async function extractNewPaliTerms(
  entry: DriveAudioEntry,
  burmText: string,
  engText: string,
  vietText: string
): Promise<number> {
  const existingIds = new Set((await loadWebsiteGlossary()).map((t) => t.id.toLowerCase()));
  let appTerms: PaliTerm[] = [];
  if (fs.existsSync(EXTRACTED_PALI_APP_PATH)) {
    try {
      const parsed = JSON.parse(
        fs.readFileSync(EXTRACTED_PALI_APP_PATH, "utf-8")
      ) as PaliTerm[];
      if (Array.isArray(parsed)) {
        appTerms = parsed;
        for (const item of appTerms) existingIds.add(item.id.toLowerCase());
      }
    } catch {
      appTerms = [];
    }
  }

  let savedList: ExtractedPaliCandidate[] = [];
  if (fs.existsSync(EXTRACTED_PALI_PATH)) {
    try {
      savedList = JSON.parse(
        fs.readFileSync(EXTRACTED_PALI_PATH, "utf-8")
      ) as ExtractedPaliCandidate[];
      for (const item of savedList) {
        existingIds.add(item.id.toLowerCase());
      }
    } catch {
      savedList = [];
    }
  }

  const schema = {
    type: "object",
    properties: {
      terms: {
        type: "array",
        items: {
          type: "object",
          properties: {
            id: { type: "string" },
            pali: { type: "string" },
            burmese: { type: "string" },
            englishTerm: { type: "string" },
            vietnameseTerm: { type: "string" },
            phoneticEn: { type: "string" },
            phoneticVi: { type: "string" },
            phoneticMy: { type: "string" },
            category: {
              type: "string",
              enum: ["foundation", "insight", "virtue", "mind", "path"],
            },
            meaningEn: { type: "string" },
            meaningVi: { type: "string" },
            meaningMy: { type: "string" },
            practiceNoteEn: { type: "string" },
            practiceNoteVi: { type: "string" },
            practiceNoteMy: { type: "string" },
            patterns: {
              type: "array",
              items: { type: "string" },
            },
          },
          required: [
            "id",
            "pali",
            "burmese",
            "englishTerm",
            "vietnameseTerm",
            "phoneticEn",
            "phoneticVi",
            "phoneticMy",
            "category",
            "meaningEn",
            "meaningVi",
            "meaningMy",
            "practiceNoteEn",
            "practiceNoteVi",
            "practiceNoteMy",
            "patterns",
          ],
        },
      },
    },
    required: ["terms"],
  };

  const guide = loadCorrectionGuide();
  const paliSystemInstruction = [
    "Extract 4 to 8 important Theravāda Pāli Dhamma terms mentioned in this talk that are NOT already in EXISTING_TERM_IDS.",
    "Provide accurate canonical Myanmar script (e.g. ဈာန်, ကမ္မဋ္ဌာန်း, ဥဒယဗ္ဗယ, စူဠသောတာပန်), concise English/Vietnamese equivalents, authentic syllable-stressed phonetics, concise meanings, practical meditation notes, and text matching patterns (Pāli with & without diacritics + Burmese script) for yogi flashcards.",
    "STRICT PHONETIC RULES:",
    "- phoneticEn MUST use ASCII Latin syllables with hyphens & CAPS stress (e.g. 'sum-SAA-rah', 'pah-TITCH-chah-sah-MOOP-paa-dah'). NEVER leave raw un-syllabified Pāli or diacritics in phoneticEn.",
    "- phoneticMy MUST use spoken Burmese Sayadaw romanization in ASCII Latin with hyphens (e.g. 'thun-dha-ya', 'thee-la', 'nayk-ban', 'doke-kha'). NEVER output Myanmar script, dots '.', or literal Pāli spelling in phoneticMy.",
    "- phoneticVi MUST use clean Vietnamese Latin syllables with hyphens (e.g. 'Săm-sa-ra', 'Pa-tích-cha-sa-múp-pa-đa'). NEVER leak Arabic, Persian, Thai, or Myanmar characters.",
    guide ? `\nREFERENCE PRONUNCIATION & BURMESE SPELLING RULES:\n${guide}` : "",
  ]
    .filter(Boolean)
    .join("\n");

  const interaction = await callWithRateLimitRetry(
    `Extract Pali terms #${entry.number}`,
    (model) =>
      gemini().interactions.create({
        model,
        system_instruction: paliSystemInstruction,
        input: `EXISTING_TERM_IDS: ${Array.from(existingIds).join(", ")}\n\nBURMESE:\n${sampleAcrossFullText(burmText, 9000)}\n\nENGLISH:\n${sampleAcrossFullText(engText, 9000)}\n\nVIETNAMESE:\n${sampleAcrossFullText(vietText, 9000)}`,
        response_format: {
          type: "text",
          mime_type: "application/json",
          schema,
        },
        generation_config: { thinking_level: "low" },
        store: false,
      })
  );

  const rawJson = stripCodeFences(interaction.output_text ?? "{}");
  const validCategories = new Set<PaliCategory>([
    "foundation",
    "insight",
    "virtue",
    "mind",
    "path",
  ]);

  let added = 0;
  try {
    const parsed = JSON.parse(rawJson) as {
      terms?: Array<
        ExtractedPaliCandidate & {
          category?: PaliCategory;
          practiceNoteEn?: string;
          practiceNoteVi?: string;
          practiceNoteMy?: string;
          patterns?: string[];
        }
      >;
    };
    for (const term of parsed.terms ?? []) {
      const cleanId = term.id
        .toLowerCase()
        .replace(/[^a-z0-9-]+/g, "-")
        .replace(/^-+|-+$/g, "");
      if (!cleanId || existingIds.has(cleanId)) continue;
      existingIds.add(cleanId);

      const category: PaliCategory =
        term.category && validCategories.has(term.category)
          ? term.category
          : "foundation";

      const patternSet = new Set<string>(
        [term.pali, term.burmese, ...(term.patterns ?? [])]
          .map((p) => p?.trim())
          .filter((p): p is string => Boolean(p) && p.length >= 2)
      );

      const sanitizeAsciiPhonetic = (raw: string, fallback: string): string => {
        const clean = raw
          .normalize("NFD")
          .replace(/[\u0300-\u036f]/g, "")
          .replace(/[^a-zA-Z0-9,\-\s]/g, " ")
          .replace(/\s+/g, " ")
          .trim();
        return clean || fallback;
      };
      const sanitizeVietPhonetic = (raw: string, fallback: string): string => {
        const clean = raw
          .replace(/[\u0600-\u06FF\u0E00-\u0E7F\u1000-\u109F]/g, "")
          .replace(/\s+/g, " ")
          .trim();
        return clean || fallback;
      };

      const safePhoneticEn = sanitizeAsciiPhonetic(term.phoneticEn, term.pali);
      const safePhoneticMy = sanitizeAsciiPhonetic(term.phoneticMy, safePhoneticEn);
      const safePhoneticVi = sanitizeVietPhonetic(term.phoneticVi, safePhoneticEn);

      appTerms.push({
        id: cleanId,
        pali: term.pali.trim(),
        burmese: term.burmese.trim(),
        englishTerm: term.englishTerm.trim(),
        vietnameseTerm: term.vietnameseTerm.trim(),
        phoneticEn: safePhoneticEn,
        phoneticVi: safePhoneticVi,
        phoneticMy: safePhoneticMy,
        category,
        meaning: {
          vi: term.meaningVi.trim(),
          en: term.meaningEn.trim(),
          my: term.meaningMy.trim(),
        },
        practiceNote: {
          vi: (term.practiceNoteVi || term.meaningVi).trim(),
          en: (term.practiceNoteEn || term.meaningEn).trim(),
          my: (term.practiceNoteMy || term.meaningMy).trim(),
        },
        patterns: Array.from(patternSet),
      });

      savedList.push({
        id: cleanId,
        pali: term.pali,
        burmese: term.burmese,
        englishTerm: term.englishTerm,
        vietnameseTerm: term.vietnameseTerm,
        phoneticEn: safePhoneticEn,
        phoneticVi: safePhoneticVi,
        phoneticMy: safePhoneticMy,
        meaningEn: term.meaningEn,
        meaningVi: term.meaningVi,
        meaningMy: term.meaningMy,
        sourceTalk: `${SERIES_NUMBER}.${entry.number} ${entry.originalTitle}`,
      });
      added += 1;
    }
  } catch {
    // Non-fatal parse error
  }

  fs.mkdirSync(path.dirname(EXTRACTED_PALI_PATH), { recursive: true });
  fs.writeFileSync(
    EXTRACTED_PALI_PATH,
    `${JSON.stringify(savedList, null, 2)}\n`,
    "utf-8"
  );
  fs.mkdirSync(path.dirname(EXTRACTED_PALI_APP_PATH), { recursive: true });
  fs.writeFileSync(
    EXTRACTED_PALI_APP_PATH,
    `${JSON.stringify(appTerms, null, 2)}\n`,
    "utf-8"
  );
  return added;
}
