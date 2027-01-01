#!/usr/bin/env python3
"""Turns a dhammatalks.org book into lesson drafts for books/translate.

    python3 books/import/from_dhammatalks.py https://www.dhammatalks.org/books/<Book>/ <book-id>

The cover, title page and copyright page become chapter 00; every following section becomes a
chapter with one lesson. Read the copyright page before you publish anything.
"""
import re
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen

DRAFTS = Path(__file__).resolve().parent.parent / "drafts"
BLOCKS = {"h1", "h2", "h3", "h4", "p", "li", "blockquote", "dt", "dd", "tr", "section", "div", "hgroup"}


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as response:
        return response.read()


class Page(HTMLParser):
    """Collects the paragraphs inside <main id="content">, each on one line."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.inside, self.current, self.paragraphs = False, "", []
        self.feed(html)

    def flush(self):
        text = re.sub(r"\s+", " ", self.current.replace("\u00ad", "")).strip()
        if text:
            self.paragraphs.append(text)
        self.current = ""

    def handle_starttag(self, tag, attrs):
        if tag == "main":
            self.inside = True
        elif self.inside and tag in BLOCKS:
            self.flush()
        elif tag in ("br", "td", "th"):
            self.current += " "

    def handle_endtag(self, tag):
        if tag == "main":
            self.flush()
            self.inside = False
        elif self.inside and tag in BLOCKS:
            self.flush()

    def handle_data(self, data):
        if self.inside:
            self.current += data


def slugify(text):
    text = unicodedata.normalize("NFKD", text).lower()
    text = re.sub(r"[\u0300-\u036f'’]", "", text)
    return re.sub(r"[^a-z0-9]+", "-", text)[:90].strip("-")


def write(folder, number, slug, paragraphs):
    folder.mkdir(parents=True, exist_ok=True)
    text = "\n\n".join(paragraphs) + "\n"
    (folder / f"{number:03d}-{slug}_eng.txt").write_text(text, encoding="utf-8")
    print(f"{folder.name}/{number:03d}-{slug}: {len(paragraphs)} paragraphs, {len(text.split())} words")


def main(url, book_id):
    url = url.rstrip("/") + "/"
    out = DRAFTS / book_id / "chapters"
    if out.exists():
        sys.exit(f"{out} already exists; remove it first to import again.")
    index = fetch(url).decode("utf-8")
    links = dict.fromkeys(re.findall(r'href="([^"]*/Section\d+\.html)"', index))
    pages = [Page(fetch(urljoin(url, link)).decode("utf-8")).paragraphs for link in links]
    if len(pages) < 3 or not all(pages):
        sys.exit("Unexpected page structure.")
    front = out / "00-front"
    write(front, 1, "title-page", pages[0])
    write(front, 2, "copyright", pages[1])
    cover = re.search(r'<img[^>]*src="([^"]+\.(jpg|jpeg|png|webp))"[^>]*alt="Book cover', index, re.I)
    if not cover:
        sys.exit("No cover found.")
    (front / f"001-title-page.{cover[2].lower()}").write_bytes(fetch(urljoin(url, cover[1])))
    for number, paragraphs in enumerate(pages[2:], 1):
        slug = slugify(paragraphs[0])
        write(out / f"{number:02d}-{slug}", 1, slug, paragraphs)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
