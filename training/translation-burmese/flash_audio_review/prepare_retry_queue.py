#!/usr/bin/env python3
"""Offline: turn the truncated spans of a finished wave into a pilot-first queue.

prepare  reads a compiled wave, picks the spans that stopped at MAX_TOKENS and
         writes new packets, manifests and queue.json. Wave 1 is a pilot of at most
         three spans; the other truncated spans and any --then-queue waves follow.
merge    combines the original wave with the finished retry waves.

No key, no network, no submission. Sending is still run_text_batch_waves.py with
fresh approved caps, and it stops for a quality receipt after the pilot.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
from aon_batch_text_review import (Block, MODES, audit_out, build_plan, read_json, sha,
                                   verify_plan_for_poll, write_json)
from compile_text_batch_waves import compile_waves
from run_text_batch_waves import private_exact_copy, queue_data

MAX_PILOT = 3
THINKING_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
ORIGIN_FILES = ("summary.json", "review_progress.csv", "candidate_findings.csv")


def truncated_spans(run, plan):
    """Spans held only because the reply was cut off. Other invalid replies need a person."""
    found = {}
    for key, pin in plan["inputs"].items():
        path = run / "receipts" / (pin["span"] + ".json")
        if not path.is_file():
            raise Block("receipt missing; run the offline compile command on this wave first")
        receipt = read_json(path)
        if receipt.get("plan_sha256") != plan["plan_sha256"] or receipt.get("request_key") != key:
            raise Block("receipt belongs to a different plan")
        if "provider_finish_reasons" not in receipt:
            raise Block("receipt has no finish reason; recompile this wave offline first")
        if receipt["status"] == "HOLD_INVALID_MODEL_RESPONSE" and receipt["provider_finish_reasons"] == ["MAX_TOKENS"]:
            found[pin["span"]] = receipt.get("usage", {}).get("prompt_tokens") or 0
    if not found:
        raise Block("no span in this wave stopped at MAX_TOKENS")
    return found


def choose_pilot(truncated, requested):
    if requested:
        if len(requested) != len(set(requested)) or len(requested) > MAX_PILOT:
            raise Block("pilot takes one to three different spans")
        if not set(requested) <= set(truncated):
            raise Block("pilot span did not stop at MAX_TOKENS in this wave")
        return sorted(requested)
    # Longest, middle and shortest prompt, so the pilot covers the range of sizes.
    by_size = sorted(truncated, key=lambda span: (truncated[span], span))
    return sorted({by_size[0], by_size[len(by_size) // 2], by_size[-1]})


def require_more_room(batch, max_output, thinking):
    """The same settings would truncate, and cost, again."""
    for item in batch["batch"]["inputConfig"]["requests"]["requests"]:
        old = item["request"]["generationConfig"]
        old_cap = old["maxOutputTokens"]
        old_level = THINKING_ORDER[old["thinkingConfig"]["thinkingLevel"]]
        level = THINKING_ORDER[thinking]
        if level > old_level or max_output < old_cap or (level == old_level and max_output == old_cap):
            raise Block("new settings leave no more room for the answer than the truncated run")


def write_wave(root, name, plan, spans, texts):
    """Write one packet and manifest holding exactly these spans. Returns the queue entry."""
    manifest = plan["manifest"]
    talk = manifest["talk_id"]
    sections = []
    for span in spans:
        for lang in MODES[manifest["review_mode"]]:
            sections.append(f"== {span} {lang} ==\n{texts[talk + ':' + span][lang]}\n")
    packet = root / (name + "_packet.txt")
    packet.touch(mode=0o600)
    packet.write_bytes("\n".join(sections).encode("utf-8"))
    path = root / (name + "_manifest.json")
    write_json(path, {"talk_id": talk, "allow_text_review": True, "review_mode": manifest["review_mode"],
                      "allowed_spans": list(spans), "held_spans": manifest["held_spans"],
                      "packets": [{"path": packet.name, "sha256": sha(packet.read_bytes())}]})
    return {"manifest": path.name, "sha256": sha(path.read_bytes())}


def copy_later_waves(root, queue, plan):
    """Bring the not-yet-sent waves of the old queue into this one, byte for byte."""
    done = set(plan["inputs"])
    entries = []
    for source in queue_data(queue)[0]:
        manifest = read_json(source)
        keys = {f'{manifest["talk_id"]}:{span}' for span in manifest["allowed_spans"]}
        if keys <= done:
            continue
        if keys & done:
            raise Block("a later wave partly repeats the finished wave")
        pin = sha(source.read_bytes())
        name = f"later_{len(entries) + 1:03d}"
        (root / name).mkdir(mode=0o700)
        private_exact_copy(source, root / name / "manifest.json", pin)
        for packet in manifest["packets"]:
            rel = Path(packet["path"])
            if rel.is_absolute() or ".." in rel.parts:
                raise Block("packet path must be manifest-relative and confined")
            target = root / name / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            private_exact_copy(source.parent / rel, target, packet["sha256"])
        entries.append({"manifest": name + "/manifest.json", "sha256": pin})
    return entries


def prepare(args):
    run = audit_out(args.run)
    root = audit_out(args.out)
    if root.exists():
        raise Block("output folder already exists; use a new one")
    plan, batch, texts = verify_plan_for_poll(run)
    summary = read_json(run / "summary.json")
    if summary.get("plan_sha256") != plan["plan_sha256"]:
        raise Block("summary belongs to a different plan")
    truncated = truncated_spans(run, plan)
    pilot = choose_pilot(truncated, args.pilot)
    require_more_room(batch, args.max_output_tokens, args.thinking_level)
    rest = sorted(set(truncated) - set(pilot))

    root.mkdir(parents=True, mode=0o700)
    try:
        return write_queue(args, run, root, plan, texts, pilot, rest)
    except BaseException:
        shutil.rmtree(root)  # only this call's own new folder
        raise


def write_queue(args, run, root, plan, texts, pilot, rest):
    origin = root / "origin"
    origin.mkdir(mode=0o700)
    for name in ORIGIN_FILES:
        private_exact_copy(run / name, origin / name, sha((run / name).read_bytes()))
    shutil.copytree(run / "receipts", origin / "receipts")

    waves = [write_wave(root, "pilot", plan, pilot, texts)]
    if rest:
        waves.append(write_wave(root, "rest", plan, rest, texts))
    if args.then_queue:
        waves += copy_later_waves(root, args.then_queue, plan)
    write_json(root / "queue.json", {"waves": waves})

    report = []
    for wave in waves:
        new, _, _ = build_plan(root / wave["manifest"], args.reference_dir, args.max_output_tokens, args.thinking_level)
        for key, pin in new["inputs"].items():
            if key in plan["inputs"] and pin["source_sha256"] != plan["inputs"][key]["source_sha256"]:
                raise Block("rebuilt packet text differs from the original request")
        report.append({"manifest": wave["manifest"], "spans": [p["span"] for p in new["inputs"].values()],
                       "plan_sha256": new["plan_sha256"],
                       "reserve_tokens": new["input_reserve_tokens"] + new["output_reserve_tokens"],
                       "reserve_usd": round(new["estimate_usd"], 6)})
    result = {"status": "PREPARED_NOT_SUBMITTED", "repairs_plan_sha256": plan["plan_sha256"],
              "thinking_level": args.thinking_level, "max_output_tokens": args.max_output_tokens, "waves": report}
    write_json(root / "prepared.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def merge(args):
    root = audit_out(args.dir)
    origin = root / "origin"
    summary = read_json(origin / "summary.json")
    old = summary["plan_sha256"]
    invalid = {(r["talk_id"], r["span_id"]) for r in map(read_json, (origin / "receipts").glob("P*.json"))
               if r["status"] == "HOLD_INVALID_MODEL_RESPONSE"}
    completed = read_json(root / "run" / "completed_waves.json")
    waves = [{"path": "origin", "plan_sha256": old, "summary_sha256": sha((origin / "summary.json").read_bytes())}]
    for wave in completed["waves"]:
        entry = dict(wave, path="run/" + wave["path"])
        receipts = [read_json(p) for p in (root / entry["path"] / "receipts").glob("P*.json")]
        if any((r["talk_id"], r["span_id"]) in invalid for r in receipts):
            entry["repairs_plan_sha256"] = old
        waves.append(entry)
    manifest = {"waves": waves}
    if "prior_accepted" in completed:
        prior = completed["prior_accepted"]
        manifest["prior_accepted"] = dict(prior, path="run/" + prior["path"])
    write_json(root / "merged_waves.json", manifest)
    print(json.dumps(compile_waves(root / "merged_waves.json", root / "merged"), ensure_ascii=False, indent=1))
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    x = sub.add_parser("prepare")
    x.add_argument("--run", type=Path, required=True, help="finished and compiled wave folder")
    x.add_argument("--reference-dir", type=Path, required=True)
    x.add_argument("--out", type=Path, required=True, help="new private folder")
    x.add_argument("--pilot", nargs="+", metavar="Pxxx", help="one to three spans; default: longest, middle, shortest")
    x.add_argument("--then-queue", type=Path, help="old queue.json whose unsent waves should follow the retry")
    x.add_argument("--thinking-level", choices=["LOW", "MEDIUM"], default="MEDIUM")
    x.add_argument("--max-output-tokens", type=int, default=4096)
    x = sub.add_parser("merge")
    x.add_argument("--dir", type=Path, required=True, help="folder made by prepare, with the runner's output in run/")
    args = p.parse_args()
    try:
        return prepare(args) if args.command == "prepare" else merge(args)
    except (Block, OSError, KeyError, ValueError) as exc:
        # Only Block messages are written by hand; other errors could quote private input.
        print("BLOCK: " + (str(exc) if isinstance(exc, Block) else "input missing, unreadable or invalid"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
