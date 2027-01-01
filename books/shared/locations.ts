import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/** The `books/` folder, wherever the command is started from. */
export const BOOKS_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

/** Value of `--name=value`, or an empty string. */
export function option(name: string): string {
  const prefix = `--${name}=`;
  return process.argv.find((a) => a.startsWith(prefix))?.slice(prefix.length).trim() ?? "";
}

/** The website repository: `--content-repo`, or `dhamma_content` beside or inside this repository. */
export function contentRepo(): string {
  const given = option("content-repo");
  const candidates = given
    ? [path.resolve(given)]
    : [path.join(BOOKS_ROOT, "..", "dhamma_content"), path.join(BOOKS_ROOT, "..", "..", "dhamma_content")];
  const found = candidates.find((dir) => fs.existsSync(path.join(dir, "public", "assets", "books")));
  if (!found) {
    console.error(`dhamma_content was not found at ${candidates.join(" or ")}. Use --content-repo=<folder>.`);
    process.exit(2);
  }
  return path.resolve(found);
}

/** Books that readers see on theartofnoting.com. */
export function publishedBooksDir(): string {
  return path.join(contentRepo(), "public", "assets", "books");
}
