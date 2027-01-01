/** Lists and downloads Burmese talks from the public Google Drive folder. */
import fs from "node:fs";
import path from "node:path";
import { SERIES_NUMBER } from "./website-files";

export interface DriveAudioEntry {
  number: string;
  numericOrder: number;
  fileId: string;
  originalTitle: string;
  fileStem: string;
}

function decodeHtmlEntities(input: string): string {
  return input
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

/**
 * Fetches the public Google Drive folder listing without requiring OAuth or exposing
 * any personal Gmail account, filtering out macOS `._*` AppleDouble stubs.
 */
export async function listPublicDriveMp3s(
  folderId: string
): Promise<DriveAudioEntry[]> {
  const url = `https://drive.google.com/embeddedfolderview?id=${encodeURIComponent(folderId)}#list`;
  const res = await fetch(url, {
    headers: { "User-Agent": "Mozilla/5.0" },
  });
  if (!res.ok) {
    throw new Error(
      `Failed to fetch public Drive folder (${res.status} ${res.statusText}).`
    );
  }
  const html = await res.text();
  const matches = [
    ...html.matchAll(
      /href="https:\/\/drive\.google\.com\/file\/d\/([a-zA-Z0-9_-]+)\/view[^"]*"[^>]*>[\s\S]*?<div class="flip-entry-title">([^<]+)<\/div>/g
    ),
  ];

  const entries: DriveAudioEntry[] = [];
  const seenIds = new Set<string>();

  for (const m of matches) {
    const fileId = m[1];
    const rawTitle = decodeHtmlEntities(m[2]).trim();
    if (!fileId || seenIds.has(fileId)) continue;
    // Skip macOS resource fork metadata files (e.g. `._(001)...mp3`)
    if (rawTitle.startsWith("._") || !/\.mp3$/i.test(rawTitle)) continue;

    seenIds.add(fileId);
    const numMatch = rawTitle.match(/^\(?(\d{1,3})\)?/);
    const numericOrder = numMatch ? Number(numMatch[1]) : 9999;
    const number = String(numericOrder).padStart(3, "0");
    const dottedNumber = `${SERIES_NUMBER}.${number}`;
    const fileStem = `${dottedNumber}_Dhamma_Talk`;
    const cleanRawTitle = rawTitle.replace(/\.mp3$/i, "").trim();
    const displayOriginalTitle = cleanRawTitle.replace(
      /^\(?\d{1,3}\)?\s*/,
      `(${dottedNumber}) `
    );

    entries.push({
      number,
      numericOrder,
      fileId,
      originalTitle: displayOriginalTitle,
      fileStem,
    });
  }

  return entries.sort(
    (a, b) =>
      a.numericOrder - b.numericOrder ||
      a.originalTitle.localeCompare(b.originalTitle)
  );
}

export async function downloadDriveFile(
  fileId: string,
  destPath: string
): Promise<void> {
  if (fs.existsSync(destPath) && fs.statSync(destPath).size > 16_384) {
    return;
  }
  fs.mkdirSync(path.dirname(destPath), { recursive: true });

  // Handle Google Drive virus-scan confirmation page for large MP3s
  const baseUrl = `https://drive.usercontent.google.com/download?id=${encodeURIComponent(fileId)}&export=download&confirm=t`;
  const res = await fetch(baseUrl, { redirect: "follow" });
  if (!res.ok) {
    throw new Error(`Drive download failed (${res.status}) for ${fileId}`);
  }
  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("text/html")) {
    throw new Error(
      `Drive returned HTML instead of MP3 for ${fileId}. Verify link sharing is set to "Anyone with the link".`
    );
  }
  const buf = Buffer.from(await res.arrayBuffer());
  if (buf.length < 4096) {
    throw new Error(`Downloaded MP3 for ${fileId} is unexpectedly small.`);
  }
  const tmp = `${destPath}.tmp`;
  fs.writeFileSync(tmp, buf);
  fs.renameSync(tmp, destPath);
}
