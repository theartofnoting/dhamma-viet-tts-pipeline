#!/usr/bin/env python3
"""Turns a Sphinx (.rst) book into lesson drafts for books/translate.

    pip install docutils==0.22
    python3 books/import/from_sphinx.py <source folder> <book-id> <file.rst>...

Give the .rst files in reading order; each becomes a chapter and each heading a lesson
(docs/FILE_BOOKS.md). Pictures are copied next to their lesson. Afterwards the script lists
every word that differs from the source, so nothing is dropped unnoticed.
"""
import collections
import re
import shutil
import sys
import unicodedata
from pathlib import Path

from docutils import nodes
from docutils.core import publish_doctree
from docutils.parsers.rst import Directive, directives, roles
from docutils.parsers.rst.roles import GenericRole

DRAFTS = Path(__file__).resolve().parent.parent / "drafts"
NON_LATIN = re.compile(r"[\u0E00-\u0E7F\u1000-\u109F\u0900-\u097F\u0D80-\u0DFF]")


class Skip(Directive):
    """Layout-only content: tables of contents, LaTeX, editors' to-do notes."""

    has_content, optional_arguments, final_argument_whitespace = True, 9, True
    option_spec = collections.defaultdict(lambda: directives.unchanged)

    def run(self):
        return []


for name in ("toctree", "raw", "only", "todo", "index"):
    directives.register_directive(name, Skip)


def slugify(text):
    text = unicodedata.normalize("NFKD", text).lower()
    text = re.sub(r"[\u0300-\u036f'’]", "", text)
    return re.sub(r"[^a-z0-9]+", "-", text)[:90].strip("-") or "untitled"


def plain(node):
    parts = []
    for child in node.findall(nodes.Text):
        parts.append(f"[{child}]" if isinstance(child.parent, (nodes.footnote_reference, nodes.label)) else str(child))
    return re.sub(r"\s+", " ", "".join(parts).replace("\u00ad", "")).strip()


def marker(item, index):
    parent = item.parent
    if isinstance(parent, nodes.bullet_list):
        return "-"
    number = int(parent.get("start", 1)) + index
    kind = parent["enumtype"]
    if kind.endswith("alpha"):
        text = chr(ord("a") + number - 1)
    elif kind.endswith("roman"):
        text = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"][number - 1]
    else:
        text = str(number)
    if kind.startswith("upper"):
        text = text.upper()
    return f"{parent.get('prefix', '')}{text}{parent.get('suffix', '.')}"


def blocks(node, images):
    """Yields the paragraphs below a node, each on one line."""
    if isinstance(node, (nodes.comment, nodes.system_message, nodes.substitution_definition, nodes.target, nodes.transition)):
        return
    if isinstance(node, nodes.image):
        images.append(node["uri"])
    elif isinstance(node, (nodes.paragraph, nodes.line, nodes.caption, nodes.term, nodes.attribution, nodes.rubric, nodes.literal_block)):
        images.extend(image["uri"] for image in node.findall(nodes.image))
        if plain(node):
            yield plain(node)
    elif isinstance(node, nodes.Admonition):
        title = next(node.findall(nodes.title), None)
        label = plain(title) if title else node.tagname.capitalize()
        for child in node.children:
            if child is not title:
                for text in blocks(child, images):
                    yield f"{label}: {text}" if label else text
                    label = ""
    elif isinstance(node, (nodes.list_item, nodes.footnote)):
        if isinstance(node, nodes.footnote):
            prefix, children = f"[{node.next_node(nodes.label).astext()}]", node.children[1:]
        else:
            prefix, children = marker(node, node.parent.index(node)), node.children
        for child in children:
            for text in blocks(child, images):
                yield f"{prefix} {text}".strip()
                prefix = ""
    elif isinstance(node, nodes.Element):
        for child in node.children:
            yield from blocks(child, images)


def lessons(section):
    """Yields (title, paragraphs, images) for a section and every section inside it."""
    paragraphs, images, nested = [], [], []
    for child in section.children[1:]:
        if isinstance(child, nodes.section):
            nested.append(child)
        else:
            paragraphs.extend(blocks(child, images))
    yield plain(section.children[0]), paragraphs, images
    for child in nested:
        yield from lessons(child)


def main(source, book_id, files):
    out = DRAFTS / book_id / "chapters"
    if out.exists():
        sys.exit(f"{out} already exists; remove it first to import again.")
    raw_words, new_words = collections.Counter(), collections.Counter()
    words = lambda text: collections.Counter(re.findall(r"\w+", text.replace("\u00ad", "")))
    for number, name in enumerate(files):
        raw = (source / name).read_text(encoding="utf-8")
        raw_words += words(raw)
        tree = publish_doctree(raw, settings_overrides={"doctitle_xform": False, "report_level": 3, "smart_quotes": False, "file_insertion_enabled": False})
        folder = out / f"{number:02d}-{slugify(Path(name).stem)}"
        folder.mkdir(parents=True)
        waiting, used, count = [], set(), 0
        loose = [n for n in tree.children if not isinstance(n, nodes.section)]
        if any(True for n in loose for _ in blocks(n, [])):
            sys.exit(f"{name}: has text before its first heading.")
        for section in tree.findall(lambda n: isinstance(n, nodes.section) and n.parent is tree):
            for title, paragraphs, images in lessons(section):
                paragraphs = [p for p in paragraphs if not NON_LATIN.search(p)]
                if not paragraphs:
                    waiting.append(title)  # A heading without text opens the next lesson.
                    continue
                count += 1
                slug = slugify(title)
                while slug in used:
                    slug += "-2"
                used.add(slug)
                stem = f"{count:03d}-{slug}"
                text = "\n\n".join([title, *waiting, *paragraphs]) + "\n"
                waiting = []
                (folder / f"{stem}_eng.txt").write_text(text, encoding="utf-8")
                new_words += words(text)
                for i, uri in enumerate(images, 1):
                    suffix = f"_{i:02d}" if len(images) > 1 else ""
                    shutil.copy(source / uri, folder / f"{stem}{suffix}{Path(uri).suffix.lower()}")
                print(f"{folder.name}/{stem}: {len(paragraphs)} paragraphs, {len(text.split())} words, {len(images)} picture(s)")
        if waiting:
            sys.exit(f"{name}: headings without text at the end: {waiting}")
    print("Only in the source:", dict(raw_words - new_words))
    print("Only in the drafts:", dict(new_words - raw_words))


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    roles.register_local_role("thai", GenericRole("thai", nodes.inline))
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])
