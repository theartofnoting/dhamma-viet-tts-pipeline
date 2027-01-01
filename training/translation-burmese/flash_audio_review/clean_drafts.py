#!/usr/bin/env python3
"""Clean English/Vietnamese drafts with the shared rules. Offline, free, no key.

Writes a new private copy and a report; the input files are never changed.

  python clean_drafts.py --queue /private/wave_queue.json --out /private/clean
  python clean_drafts.py --manifest /private/manifest.json --out /private/clean
  python clean_drafts.py --en EN.txt --vi VI.txt [--raw RAW.txt] --out /private/clean
"""
import argparse
from collections import Counter
import os
from pathlib import Path
import re
import sys
from aon_batch_text_review import Block, MODES, audit_out, load_manifest, private_csv, read_json, sha, write_json
from draft_rules import RULES, clean_talk
from run_text_batch_waves import private_exact_copy, queue_data

DRAFT = re.compile(r"(?ms)^(?P<head>\[?(?P<id>P\d{3}) (?P<lang>EN|VI)\]?[ \t]*\r?\n)(?P<body>.*?)(?=^\[?(?P=id) END\]?[ \t]*\r?$)")


def write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return sha(data)


def clean_manifests(paths, out):
    """Waves of one talk are cleaned together, so they share footnote evidence."""
    loaded = [(p, *load_manifest(p)) for p in paths]
    talks = {}
    for i, (_, m, spans) in enumerate(loaded):
        talk = talks.setdefault(m["talk_id"], {})
        if set(talk) & set(spans):
            raise Block("duplicate talk/span across manifests")
        talk.update(spans)
    cleaned, fixes, asks = {}, [], []
    for talk, spans in talks.items():
        cleaned[talk], f, a = clean_talk(spans)
        fixes += [dict(x, talk=talk) for x in f]
        asks += [dict(x, talk=talk) for x in a]
    entries = []
    for i, (source, m, spans) in enumerate(loaded, 1):
        folder = out / f"wave_{i:03d}"
        text = "\n".join(f"== {s} {lang} ==\n{cleaned[m['talk_id']][s][lang]}\n"
                         for s in m["allowed_spans"] for lang in MODES[m["review_mode"]])
        pin = write_private(folder / "packet.txt", text.encode("utf-8"))
        manifest = {k: m[k] for k in ("talk_id", "allow_text_review", "review_mode", "allowed_spans", "held_spans")}
        write_json(folder / "manifest.json", dict(manifest, packets=[{"path": "packet.txt", "sha256": pin}]))
        entries.append({"manifest": f"wave_{i:03d}/manifest.json", "sha256": sha((folder / "manifest.json").read_bytes()),
                        "source_manifest_sha256": sha(Path(source).read_bytes())})
    return entries, fixes, asks


def clean_files(args, out):
    texts, spans = {}, {}
    for lang, path in (("EN", args.en), ("VI", args.vi)):
        texts[lang] = path.read_bytes().decode("utf-8-sig")
        for m in DRAFT.finditer(texts[lang]):
            if m["lang"] != lang or lang in spans.setdefault(m["id"], {}):
                raise Block("draft file has a wrong-language or duplicate span")
            spans[m["id"]][lang] = m["body"]
    if not spans or any(set(p) != {"EN", "VI"} for p in spans.values()):
        raise Block("English and Vietnamese files must hold the same [Pxxx EN]/[Pxxx VI] … [Pxxx END] spans")
    raw = args.raw.read_bytes().decode("utf-8-sig") if args.raw else None
    cleaned, fixes, asks = clean_talk(spans, raw)
    entries = []
    for lang, path in (("EN", args.en), ("VI", args.vi)):
        new = DRAFT.sub(lambda m: m["head"] + cleaned[m["id"]][lang].rstrip("\r\n") + "\n", texts[lang])
        entries.append({"file": path.name, "before_sha256": sha(path.read_bytes()), "sha256": write_private(out / path.name, new.encode("utf-8"))})
    return entries, fixes, asks


def run(args):
    out = audit_out(args.out)
    if out.exists():
        raise Block("output folder already exists; use a new one")
    chosen = [bool(args.queue), bool(args.manifest), bool(args.en or args.vi)]
    if sum(chosen) != 1 or bool(args.en) != bool(args.vi) or (args.raw and not args.en):
        raise Block("choose one input: --queue, --manifest, or --en with --vi")
    if args.en:
        entries, fixes, asks = clean_files(args, out)
    else:
        paths, prior = queue_data(args.queue) if args.queue else ([args.manifest], None)
        entries, fixes, asks = clean_manifests(paths, out)
        queue = {"waves": [{k: e[k] for k in ("manifest", "sha256")} for e in entries]}
        if prior:
            private_exact_copy(prior[0], out / "prior_accepted.csv", prior[1])
            queue["prior_accepted"] = {"path": "prior_accepted.csv", "sha256": prior[1]}
        write_json(out / "queue.json", queue)
    fields = ["talk", "span", "lang", "action", "rule", "meaning", "text", "detail"]
    rows = [dict(x, action="FIXED", text=x["before"], detail=x["removed"].strip()) for x in fixes]
    rows += [dict(x, action="ASK_PERSON") for x in asks]
    private_csv(out / "clean_report.csv", fields, [dict(r, meaning=RULES[r["rule"]]) for r in rows])
    summary = {"status": "CLEANED_NOT_REVIEWED", "fixed": dict(Counter(x["rule"] for x in fixes)),
               "ask_person": dict(Counter(x["rule"] for x in asks)), "outputs": entries}
    write_json(out / "clean_summary.json", summary)
    print("Cleaned copy written. Fixed:", summary["fixed"] or "nothing", "| needs a person:", summary["ask_person"] or "nothing")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("queue", "manifest", "en", "vi", "raw"):
        p.add_argument("--" + name, type=Path)
    p.add_argument("--out", type=Path, required=True, help="new private folder outside Git")
    try:
        return run(p.parse_args())
    except (Block, ValueError, OSError) as exc:
        print("BLOCK:", exc if isinstance(exc, (Block, ValueError)) else type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
