"""Rules that clean English/Vietnamese drafts before anybody, or any paid model, reviews them.

Two outcomes only:
  FIX   the rule can prove the characters are an export artefact, so it removes them;
  ASK   it looks wrong but could be real speech, so the text stays and a person decides.

The Burmese text is evidence. It is read here and never changed.
Pure functions: no files, no network. To add a rule, add a function to FIXERS or ASKERS
and a test with one case it must catch and one case it must leave alone.
"""
from collections import Counter
import re
import unicodedata

RULES = {
    "UNICODE": "chữ tổ hợp rời hoặc ký tự ẩn",
    "MARKDOWN_ESCAPE": "dấu gạch chéo ngược thừa do xuất Markdown",
    "LEAKED_HEADING": "tiêu đề hoặc nhãn đoạn lọt vào nội dung",
    "CITATION": "số chú thích dính vào câu",
    "CITATION_UNSURE": "số đứng ở chỗ hay có chú thích nhưng có thể là số thật",
    "SPAN_LABEL": "nhãn hoặc ghi chú của đoạn khác nằm trong nội dung",
    "NUMBERS_EN_VI": "số trong bản Anh và bản Việt khác nhau",
    "NUMBER_MISSING": "số viết bằng chữ số trong bản Miến không có trong bản dịch",
    "UNCERTAIN_COUNT": "số dấu UNCERTAIN của bản Anh và bản Việt khác nhau",
    "BURMESE_LEFT": "còn chữ Miến nằm ngoài dấu UNCERTAIN",
    "REPEATED": "một câu dài lặp lại từ ba lần liền nhau",
}
MY = "\u1000-\u109f\ua9e0-\ua9ff\uaa60-\uaa7f"
MY_RUN = re.compile(f"[{MY}]+")
MARKERS = re.compile(r"UNCERTAIN|ORIGINAL RECITATION", re.I)
DENSE = 3  # this many citation-like groups in one span is an export habit, not speech

NUM = r"\d{1,3}"
LIST = rf"{NUM}(?: ?[-–] ?{NUM})?(?:, ?{NUM}(?: ?[-–] ?{NUM})?)*"
NOT_MORE_DIGITS = r"(?! ?[,.:/–-] ?\d|\d)"
BRACKETED = re.compile(rf"[ \u00a0]*(?:\[ ?(?P<a>{LIST}) ?\]|【(?P<b>[^】\n]{{1,20}})】)")
SUPER = re.compile(r"(?<=[^\W\d_]{2}|.[.?!,;:)\"”’])[⁰¹²³⁴-⁹]+(?:[⁻,˒ ]*[⁰¹²³⁴-⁹]+)*")
# Tool markers such as 【4†source】 are export artefacts wherever they are.
TOOL = re.compile(r"[ \u00a0]*【\d{1,4}(?::\d{1,3})?†[A-Za-z0-9 .:_–-]{0,40}】")
UNCHECKED = "chưa kiểm được với bản Miến"
UNIT = "có thể là đơn vị đo"
UNIT_POWER = re.compile(r"(?<![^\W\d_])(?:km|cm|mm|m)$")
BARE = re.compile(rf"(?P<gap>[ \u00a0]*)(?<![\d.,:/–-])(?P<nums>{LIST}){NOT_MORE_DIGITS}")
ENDS = ".?!;:,…)]\"”’»*—"
STOPS = ".?!…"

# A number right after one of these words is normally the speaker's own number.
COUNTERS = set("""
no number numbers verse verses chapter chapters page pages day days stage stages step steps part parts
talk talks item items group groups volume vol book question questions count counted counting sutta dhp dn mn
sn an ud iti snp thag thig vin ps vism số câu kệ chương trang ngày tầng bước phần bài tập mục nhóm quyển
điều đếm kinh pháp thứ lần năm tháng
""".split())
LINKING = set("""
is are was were be at in on of about only aged age to from by than for and or with just nearly around
là lúc có khoảng chỉ được tuổi hơn đến và hoặc với gần cỡ chừng mới đủ tới trong còn
""".split())

UNITS = {1: ("တစ်",), 2: ("နှစ်",), 3: ("သုံး",), 4: ("လေး",), 5: ("ငါး",), 6: ("ခြောက်",),
         7: ("ခုနစ်", "ခုနှစ်", "ခွန်"), 8: ("ရှစ်",), 9: ("ကိုး",)}
SCALE = {"ဆယ်": 10, "ရာ": 100, "ထောင်": 1000, "သောင်း": 10_000, "သိန်း": 100_000, "သန်း": 1_000_000, "ကုဋေ": 10_000_000}
DIGITS = str.maketrans("၀၁၂၃၄၅၆၇၈၉", "0123456789")
RAW_LABEL = re.compile(r"P\d{3}")
# Typists write the letter ဝ for the zero ၀. It is a zero after a digit unless it starts a word.
WA_ZERO = re.compile(r"(?<=[0-9၀-၉])ဝ+(?![\u102b-\u103e]|[\u1000-\u1021](?:\u1037?\u103a|\u1039))")


def spoken(n):
    """Burmese ways of saying 1..99, as regex alternatives."""
    if n in UNITS:
        return "(?:%s)" % "|".join(UNITS[n])
    if not 10 <= n <= 99:
        return None
    ten, unit = divmod(n, 10)
    head = "(?:(?:%s)?ဆ)" % "|".join(UNITS[1]) if ten == 1 else spoken(ten) + "ဆ"
    return head + "ယ်" if not unit else head + "ယ[့်]{1,2}" + spoken(unit)


def raw_numbers(raw):
    """Values written with digits in the Burmese text, including 3 + သိန်း = 300000."""
    text = RAW_LABEL.sub(" ", raw or "")
    text = WA_ZERO.sub(lambda m: "0" * len(m[0]), text).translate(DIGITS)
    found = set()
    for m in re.finditer(r"\d[\d,]*", text):
        value = int(m[0].replace(",", "") or 0)
        found.add(value)
        for word, size in SCALE.items():
            if text.startswith(word, m.end()):
                found.discard(value)
                found.add(value * size)
    return found


def said_in_row(nums, raw):
    """The speaker really says these numbers one after another."""
    words = [spoken(n) for n in nums]
    # Words for 1-9 occur everywhere, so they must touch; 10-99 are distinctive enough to allow "and".
    gap = r".{0,15}?" if min(nums) >= 10 else r"[\s၊,]*"
    return bool(raw) and len(nums) > 1 and all(words) and re.search(gap.join(words), raw) is not None


def absent(nums, ctx):
    """The Burmese was checked and the speaker says none of these. Frequency is only a sign, never proof."""
    heard = re.sub(r"[\s\u200b]", "", ctx["raw"])  # spacing must not hide a spoken number
    # Without a known spoken form (0, 100 and up) nothing can be checked.
    # Colloquial Burmese shortens တစ် (one) to တ (တပါး), indistinguishable from other words.
    return bool(nums and 1 not in nums and MY_RUN.search(heard)) and all(
        n not in ctx["numbers"] and spoken(n) is not None and not re.search(spoken(n), heard) for n in nums)


def expand(nums):
    return [int(n) for n in re.findall(r"\d+", nums)]


def fix(rule, text, start, end, new=""):
    return {"rule": rule, "before": text[max(0, start - 40):end + 15], "removed": text[start:end], "new": new}


def ask(rule, where, detail):
    return {"rule": rule, "text": where, "detail": detail}


# ---- rules that change text. Each returns (new text, fixes, asks) ----

def unicode_rule(text, ctx):
    def tidy(part):
        part = re.sub("[\u200b\u2060\ufeff\u00ad]", "", part).replace("\u00a0", " ")
        return unicodedata.normalize("NFC", part)
    # Burmese kept inside a draft must stay identical to the source, so only tidy around it.
    out = "".join(p if MY_RUN.match(p) else tidy(p) for p in re.split(f"([{MY}](?:\u200b?[{MY}])*)", text))
    return out, ([{"rule": "UNICODE", "before": "", "removed": "", "new": ""}] if out != text else []), []


def escape_rule(text, ctx):
    pattern = re.compile(r"\\+(?=[.!?,;:()\[\]#+~>=|{}&'\"-])")
    return pattern.sub("", text), [fix("MARKDOWN_ESCAPE", text, *m.span()) for m in pattern.finditer(text)], []


def heading_rule(text, ctx):
    kept, fixes, asks = [], [], []
    for line in text.splitlines(keepends=True):
        bare = line.strip().strip("*#[] \t").upper()
        marked = line.strip()[:1] in ("#", "*", "[")
        if marked and bare in ("ENGLISH", "VIETNAMESE", "BURMESE", "RAW", "EN", "VI", "TIẾNG ANH", "TIẾNG VIỆT", "TIẾNG MIẾN"):
            fixes.append(fix("LEAKED_HEADING", line, 0, len(line)))
        elif marked and re.fullmatch(r"P\d{3}", bare):
            if bare == ctx["span"]:
                fixes.append(fix("LEAKED_HEADING", line, 0, len(line)))
                continue
            asks.append(ask("SPAN_LABEL", line.strip(), "đoạn này là " + ctx["span"]))
            kept.append(line)
            continue
        elif re.match(r"\[P\d{3}\b", line.strip()):
            asks.append(ask("SPAN_LABEL", line.strip()[:80], "ghi chú về một đoạn lọt vào nội dung"))
            kept.append(line)
        else:
            kept.append(line)
    return ("".join(kept).strip("\r\n \t") if fixes else text), fixes, asks


def noted(text):
    """Every bracketed or superscript group, in order."""
    return sorted((m for p in (BRACKETED, SUPER, TOOL) for m in p.finditer(text)
                   if p is TOOL or not TOOL.fullmatch(m[0])), key=lambda m: m.start())


def joined(spans):
    """Merge touching spans: neighbours such as [1][2] stand in one place."""
    runs = []
    for a, b in sorted(spans):
        if runs and a <= runs[-1][1]:
            runs[-1][1] = max(b, runs[-1][1])
        else:
            runs.append([a, b])
    return runs


def place(before, after):
    """(does a clause end here, the word just before unless a sentence stop separates it)"""
    rest = after.lstrip(" ")
    after_stop = before.rstrip("*\"”’»)")[-1:] in STOPS
    if after_stop:
        strong = not rest or rest[0] in "\r\n" or rest[0].isupper() or rest[0] in "\"“*‘" + ENDS
    else:
        strong = not rest or rest[0] in "\r\n" or rest[0] in ENDS
    word = re.search(r"([^\W\d_]+)[^\w]*$", before)
    return strong, word[1].lower() if word and not after_stop else ""


def candidates(text):
    """Numbers sitting where NotebookLM drops its footnotes: at the end of a clause."""
    inside = [m.span() for m in noted(text)]
    runs = joined(inside)
    for m in BARE.finditer(text):
        start, end = m.span()
        nums = expand(m["nums"])
        before, after = text[:start], text[end:]
        if any(start < b and a < end for a, b in inside):
            continue
        if not before.strip() or (not m["gap"] and not (before[-1].islower() and len(nums) > 1)):
            continue
        if before[-1].isspace() or MY_RUN.fullmatch(before[-1]) and len(nums) == 1:
            continue
        # Look past bracketed groups next to the number, so that one run settles both.
        lo = next((a for a, b in runs if b == start), start)
        hi = next((b for a, b in runs if a == end), end)
        strong, word = place(text[:lo], text[hi:])
        yield {"span": (start, end), "nums": nums, "strong": strong, "word": word}


def real_number(c, ctx):
    """Why this may be the speaker's own number, or None."""
    if ctx["numbers"] and set(c["nums"]) <= ctx["numbers"]:
        return "số này có trong bản Miến"
    if said_in_row(c["nums"], ctx["raw"]):
        return "bản Miến có đọc các số này liền nhau"
    n = c["nums"][0]
    if len(c["nums"]) == 1 and n >= 10 and spoken(n) and re.search(spoken(n), ctx["raw"]):
        return "bản Miến có đọc số này bằng chữ"
    if not ctx["raw"] and len(c["nums"]) > 2 and c["nums"] == list(range(1, len(c["nums"]) + 1)):
        return "giống đang đếm 1, 2, 3 và không có bản Miến để đối chiếu"
    # "steps 15, 16" looks real, unless 15, 16 is already a proven footnote of this talk.
    if c["word"] in COUNTERS | LINKING and ctx["seen"][tuple(c["nums"])] < 2:
        return "đứng sau chữ “%s”" % c["word"]
    return None


def groups(text, ctx):
    return [c for c in candidates(text) if c["strong"] and len(c["nums"]) > 1 and not real_number(c, ctx)]


def alike(a, b):
    """Could b be a mishearing of a: same length and a digit in the same place (88, 18)."""
    a, b = str(a), str(b)
    return len(a) == len(b) and any(x == y for x, y in zip(a, b))


def patterned(g, ctx, lang):
    return not g["why"] and (ctx["notes"][lang] >= DENSE or set(g["nums"]) <= ctx["known"])


def proven(g, ctx, lang):
    return patterned(g, ctx, lang) and g["absent"]


def held_numbers(found, ctx):
    """found: {"EN": groups, "VI": groups} of one span. What each language keeps, the other must keep."""
    kept = {lang: {n for g in gs if g["why"] != UNIT and not proven(g, ctx, lang) for n in g["nums"]}
            for lang, gs in found.items()}
    changed = True
    while changed:
        changed = False
        for lang, other in (("EN", "VI"), ("VI", "EN")):
            for g in found[lang]:
                if kept[other] & set(g["nums"]) and not set(g["nums"]) <= kept[lang]:
                    kept[lang] |= set(g["nums"])
                    changed = True
    return {"EN": kept["VI"], "VI": kept["EN"]}


def bare_rule(text, ctx):
    """(spans to cut, asks) for numbers without brackets. One decision, also read by bracketed()."""
    cuts, asks = [], []
    found = groups(text, ctx)
    dense = len(found) >= DENSE
    here = {n for c in found for n in c["nums"]} if dense else set()
    singles = Counter(c["nums"][0] for c in candidates(text)
                      if c["strong"] and len(c["nums"]) == 1 and not real_number(c, ctx))
    for c in candidates(text):
        a, b = c["span"]
        nums = set(c["nums"])
        why = real_number(c, ctx)
        if len(nums) > 1:
            proof = dense or nums <= ctx["known"]
            if c["strong"] and proof and not why and absent(nums, ctx):
                cuts.append((a, b))
            elif c["strong"] or nums <= (here | ctx["known"]):
                asks.append(ask("CITATION_UNSURE", text[max(0, a - 40):b + 15], why or ((UNCHECKED if proof else "không đủ bằng chứng là chú thích") if c["strong"] else "nằm giữa câu")))
        elif c["strong"] and not why and (nums <= here or singles[c["nums"][0]] >= DENSE):
            if absent(nums, ctx):
                cuts.append((a, b))
            else:
                asks.append(ask("CITATION_UNSURE", text[max(0, a - 40):b + 15], UNCHECKED))
        elif c["strong"] and not why and nums <= ctx["known"]:
            asks.append(ask("CITATION_UNSURE", text[max(0, a - 40):b + 15], "một số lẻ trùng với số chú thích"))
    return cuts, asks


def bracketed(text, ctx):
    """Bracketed and superscript groups with the reason to keep each one, or None if proof may remove it."""
    found = noted(text)
    # Judge a group by what surrounds it once its neighbours, bare footnotes included, are gone.
    gone = bare_rule(text, ctx)[0]
    runs = joined([m.span() for m in found] + gone)
    have = set(draft_numbers(text, "EN")) | set(draft_numbers(text, "VI"))
    # With its own Burmese any missing number counts; with whole-talk Burmese only a look-alike one does.
    if not ctx["own_raw"]:
        have = ctx["talk_have"][ctx["lang"]]
    missing = sorted(n for n in ctx["numbers"] if n >= 10 and str(n) not in have)
    for m in found:
        if TOOL.fullmatch(m[0]):
            continue
        a, b = m.span()
        lo, hi = next(r for r in runs if r[0] <= a < r[1])
        content = m.groupdict().get("b")
        nums = expand(unicodedata.normalize("NFKC", m[0]))
        strong, word = place(text[:lo], text[hi:])
        if text[:a].strip() == "" or text[:a].endswith("\n"):
            why = "số trong ngoặc ở đầu dòng"
        elif content is not None and not re.fullmatch(rf" ?{LIST} ?", content):
            why = "trong ngoặc không phải chỉ có số"
        elif m[0] in ("²", "³") and UNIT_POWER.search(text[:a]):
            why = UNIT
        elif not strong:
            why = "nằm giữa câu"
        else:
            why = real_number({"nums": nums, "word": word}, ctx)
            unmatched = missing if ctx["own_raw"] else [n for n in missing if nums and alike(n, nums[0])]
            if not why and len(nums) == 1 and unmatched:
                why = "bản Miến có số %s chưa khớp với bản dịch" % ", ".join(map(str, unmatched))
        yield {"span": (a, b), "nums": nums, "why": why, "absent": absent(nums, ctx)}


def citation_rule(text, ctx):
    cuts, asks, tools = [], [], [m.span() for m in TOOL.finditer(text)]
    for c in bracketed(text, ctx):
        a, b = c["span"]
        sure = proven(c, ctx, ctx["lang"])
        if sure and not ctx["held"][ctx["lang"]] & set(c["nums"]):
            cuts.append((a, b))
        else:
            why = c["why"] or ("bản kia giữ số này" if sure else
                               UNCHECKED if patterned(c, ctx, ctx["lang"]) else "không đủ bằng chứng là chú thích")
            asks.append(ask("CITATION_UNSURE", text[max(0, a - 40):b + 30].strip(), why))
    bare_cuts, bare_asks = bare_rule(text, ctx)
    cuts += bare_cuts
    asks += bare_asks
    cuts = sorted(set(cuts))
    # A leaked tool label carries letters, so it is filed as a leaked label for prove().
    out, last = [], 0
    for a, b in sorted(cuts + tools):
        if a < last:
            raise ValueError("overlapping citation match")
        out.append(text[last:a])
        last = b
    fixes = [fix("CITATION", text, a, b) for a, b in cuts] + [fix("LEAKED_HEADING", text, a, b) for a, b in tools]
    return "".join(out) + text[last:], fixes, asks


FIXERS = (unicode_rule, escape_rule, heading_rule, citation_rule)


# ---- rules that only ask. Each gets the cleaned parts of one span ----

def draft_numbers(text, lang):
    sep = "." if lang == "VI" else ","
    body = MY_RUN.sub(" ", text)
    return Counter(re.sub(r"\D", "", m) if re.fullmatch(rf"\d{{1,3}}(?:\{sep}\d{{3}})+", m) else m
                   for m in re.findall(r"\d+(?:[.,:]\d+)*", body))


SMALL = {"EN": "zero one two three four five six seven eight nine ten".split(),
         "VI": "không một hai ba bốn năm sáu bảy tám chín mười".split()}


def ask_numbers(span, parts, ctx):
    if {"EN", "VI"} <= set(parts):
        en, vi = draft_numbers(parts["EN"], "EN"), draft_numbers(parts["VI"], "VI")
        if en != vi:
            yield ask("NUMBERS_EN_VI", "", "EN có thêm %s; VI có thêm %s" % (sorted((en - vi).elements()), sorted((vi - en).elements())))
    if ctx["own_raw"]:
        for lang in ("EN", "VI"):
            have = draft_numbers(parts.get(lang, ""), lang)
            for n in sorted(ctx["numbers"]):
                in_words = n <= 10 and re.search(rf"\b{SMALL[lang][n]}\b", parts.get(lang, ""), re.I)
                if lang in parts and str(n) not in have and not in_words:
                    yield ask("NUMBER_MISSING", "", f"{lang}: {n}")


def ask_markers(span, parts, ctx):
    n = {lang: len(re.findall("UNCERTAIN", t)) for lang, t in parts.items() if lang != "RAW"}
    if len(set(n.values())) > 1:
        yield ask("UNCERTAIN_COUNT", "", str(n))
    for lang, text in parts.items():
        if lang == "RAW":
            continue
        rest = re.sub(rf"\[?UNCERTAIN\]?[ :]*[{MY}\s၊။.…\"“”'()-]*", " ", text)
        for m in MY_RUN.finditer(rest):
            if "ORIGINAL RECITATION" not in text:
                yield ask("BURMESE_LEFT", m[0], lang)


def ask_repeats(span, parts, ctx):
    for lang, text in parts.items():
        if lang == "RAW":
            continue
        s = [x.strip() for x in re.split(r"(?<=[.?!])\s+", text)]
        for a, b, c in zip(s, s[1:], s[2:]):
            if a == b == c and len(a) >= 20:
                yield ask("REPEATED", a[:80], lang)
                break


ASKERS = (ask_numbers, ask_markers, ask_repeats)


# ---- running them ----

def letters(text):
    return "".join(ch for ch in unicodedata.normalize("NFC", text) if unicodedata.category(ch)[0] in "LM")


def prove(before, after, fixes):
    """Whatever the rules did, words, Burmese, markers and every other number must survive."""
    gone = "".join(f["removed"] for f in fixes if f["rule"] == "LEAKED_HEADING")
    cited = Counter(re.findall(r"\d+", " ".join(f["removed"] for f in fixes)))
    ok = (Counter(letters(before)) - Counter(letters(gone)) == Counter(letters(after))
          and MY_RUN.findall(before) == MY_RUN.findall(after)
          and len(MARKERS.findall(before)) == len(MARKERS.findall(after))
          and Counter(re.findall(r"\d+", before)) - cited == Counter(re.findall(r"\d+", after)))
    if not ok:
        raise ValueError("cleaning would change more than export artefacts")


def clean_talk(spans, whole_raw=None):
    """spans: {"P001": {"RAW":…, "EN":…, "VI":…}} of one talk; RAW may be absent.

    whole_raw: Burmese of the full talk, when it is not split into spans.
    Returns (clean spans, fixes, asks). Running it again on the result finds nothing to fix.
    """
    ctx = {}
    for span, parts in spans.items():
        raw = parts.get("RAW") or whole_raw or ""
        ctx[span] = {"span": span, "raw": raw, "numbers": raw_numbers(raw), "known": set(), "seen": Counter(), "own_raw": "RAW" in parts}
    out = {span: dict(parts) for span, parts in spans.items()}
    fixes, asks = [], []
    for rule in FIXERS:
        if rule is citation_rule:
            # Footnote numbers proven in one span also explain a lone group elsewhere in the talk.
            known, seen = set(), Counter()
            for span, parts in out.items():
                for lang in ("EN", "VI"):
                    found = groups(parts.get(lang, ""), ctx[span])
                    if len(found) >= DENSE:
                        known |= {n for c in found for n in c["nums"]}
                        seen.update(tuple(c["nums"]) for c in found if len(c["nums"]) > 1)
            for c in ctx.values():
                c["known"], c["seen"] = known, seen
            # Decide both languages of every span before any footnote is cut.
            have = {lang: {n for parts in out.values() for n in draft_numbers(parts.get(lang, ""), lang)} for lang in ("EN", "VI")}
            found = {span: {} for span in out}
            for span, parts in out.items():
                for lang in ("EN", "VI"):
                    ctx[span].update(lang=lang, talk_have=have)
                    found[span][lang] = list(bracketed(parts.get(lang, ""), ctx[span]))
            # Footnote numbers differ each time, so count the removable-looking groups of the whole talk.
            notes = {lang: sum(not g["why"] for f in found.values() for g in f[lang]) for lang in ("EN", "VI")}
            for span, c in ctx.items():
                c["notes"] = notes
                c["held"] = held_numbers(found[span], c)
        for span, parts in out.items():
            for lang in ("EN", "VI"):
                if lang not in parts:
                    continue
                ctx[span]["lang"] = lang
                new, f, a = rule(parts[lang], ctx[span])
                prove(parts[lang], new, f)
                parts[lang] = new
                fixes += [dict(x, span=span, lang=lang) for x in f]
                asks += [dict(x, span=span, lang=lang) for x in a]
    for span, parts in out.items():
        for asker in ASKERS:
            asks += [dict(x, span=span, lang="EN+VI") for x in asker(span, parts, ctx[span])]
    return out, fixes, asks
