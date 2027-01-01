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
    text = RAW_LABEL.sub(" ", raw or "").translate(DIGITS)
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


def candidates(text):
    """Numbers sitting where NotebookLM drops its footnotes: at the end of a clause."""
    for m in BARE.finditer(text):
        start, end = m.span()
        nums = expand(m["nums"])
        before, after = text[:start], text[end:]
        if not before.strip() or (not m["gap"] and not (before[-1].islower() and len(nums) > 1)):
            continue
        if before[-1].isspace() or MY_RUN.fullmatch(before[-1]) and len(nums) == 1:
            continue
        rest = after.lstrip(" ")
        after_stop = before.rstrip("*\"”’»)")[-1:] in STOPS
        if after_stop:
            strong = not rest or rest[0] in "\r\n" or rest[0].isupper() or rest[0] in "\"“*‘" + ENDS
        else:
            strong = not rest or rest[0] in "\r\n" or rest[0] in ENDS
        word = re.search(r"([^\W\d_]+)[^\w]*$", before)
        yield {"span": (start, end), "nums": nums, "strong": strong, "word": word[1].lower() if word and not after_stop else ""}


def real_number(c, ctx):
    """Why this may be the speaker's own number, or None."""
    if ctx["numbers"] and set(c["nums"]) <= ctx["numbers"]:
        return "số này có trong bản Miến"
    if said_in_row(c["nums"], ctx["raw"]):
        return "bản Miến có đọc các số này liền nhau"
    if not ctx["raw"] and len(c["nums"]) > 2 and c["nums"] == list(range(1, len(c["nums"]) + 1)):
        return "giống đang đếm 1, 2, 3 và không có bản Miến để đối chiếu"
    # "steps 15, 16" looks real, unless 15, 16 is already a proven footnote of this talk.
    if c["word"] in COUNTERS | LINKING and ctx["seen"][tuple(c["nums"])] < 2:
        return "đứng sau chữ “%s”" % c["word"]
    return None


def groups(text, ctx):
    return [c for c in candidates(text) if c["strong"] and len(c["nums"]) > 1 and not real_number(c, ctx)]


def citation_rule(text, ctx):
    cuts, asks = [], []
    for m in [*BRACKETED.finditer(text), *SUPER.finditer(text)]:
        if text[:m.start()].strip() == "" or text[:m.start()].endswith("\n"):
            asks.append(ask("CITATION_UNSURE", text[m.start():m.end() + 30].strip(), "số trong ngoặc ở đầu dòng"))
        else:
            cuts.append(m.span())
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
            if c["strong"] and proof and not why:
                cuts.append((a, b))
            elif c["strong"] or nums <= (here | ctx["known"]):
                asks.append(ask("CITATION_UNSURE", text[max(0, a - 40):b + 15], why or ("không đủ bằng chứng là chú thích" if c["strong"] else "nằm giữa câu")))
        elif c["strong"] and not why and (nums <= here or singles[c["nums"][0]] >= DENSE):
            cuts.append((a, b))
        elif c["strong"] and not why and nums <= ctx["known"]:
            asks.append(ask("CITATION_UNSURE", text[max(0, a - 40):b + 15], "một số lẻ trùng với số chú thích"))
    out, last = [], 0
    cuts = sorted(set(cuts))
    for a, b in cuts:
        if a < last:
            raise ValueError("overlapping citation match")
        out.append(text[last:a])
        last = b
    return "".join(out) + text[last:], [fix("CITATION", text, a, b) for a, b in cuts], asks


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
        for span, parts in out.items():
            for lang in ("EN", "VI"):
                if lang not in parts:
                    continue
                new, f, a = rule(parts[lang], ctx[span])
                prove(parts[lang], new, f)
                parts[lang] = new
                fixes += [dict(x, span=span, lang=lang) for x in f]
                asks += [dict(x, span=span, lang=lang) for x in a]
    for span, parts in out.items():
        for asker in ASKERS:
            asks += [dict(x, span=span, lang="EN+VI") for x in asker(span, parts, ctx[span])]
    return out, fixes, asks
