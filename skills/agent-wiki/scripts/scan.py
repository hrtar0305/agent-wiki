"""Parse Markdown into blocks for check.py and wording.py, and find content one document says more than once
or gives two values for.
Standard library only.

usage: python scan.py doc.md [--top N]

Run alone, it prints section sizes, the share of tables and code, and every group of duplicate
candidates with line numbers, best first, then conflict candidates (the same wording around a different
number); --top N prints only the first N of each. A candidate is a cue to review, not a verdict: the
scores come from shared wording, names and numbers.
"""
import io
import math
import re
import sys
from collections import Counter, defaultdict

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+\S")
ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
RULE = re.compile(r"^([-*_])(?:\s*\1){2,}$")
TABLE_RULE = re.compile(r"^\|?[\s:|-]+\|[\s:|-]*$")
URL = re.compile(r"https?://[^\s)>\]]+")
# The space after a sentence: after . ! or ?, and after bold, a quote or a bracket that closes it.
STOP = re.compile(r"(?:(?<=[.!?])|(?<=[.!?]\*\*)|(?<=[.!?][\"'”’)]))\s+")
TICK = re.compile(r"`([^`\n]{2,60})`")
WORD = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_.-]{3,}")
# Dates, money, decimals, and numbers with a unit. Korean units attach to the number and
# take no word boundary after them, because particles follow ("20개를", "3주차").
# 만 counts as a unit only before another unit ("5만 명"): alone it is also the particle
# "only" ("0.5만 센다").
NUM = re.compile(
    r"(?<![\w.§])(?:"
    r"\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}월\s?\d{1,2}일"
    r"|\$\s?\d+(?:,\d{3})*(?:\.\d+)?"
    r"|\d+(?:[.,]\d+)*(?:%p|%|\s?(?:ms|MiB|GB|MB|KB|LOC)(?![A-Za-z0-9])|초|분|시간|일|주|개월|년|개|건|명|회|번|곳|행|줄|자|원|배|점|만(?=\s?(?:원|명|개|건|회|자|줄|[A-Za-z])))"
    r"|\d+\.\d+"
    r")"
)


def read(path):
    return io.open(path, encoding="utf-8-sig").read()


class Doc:
    def __init__(self):
        self.blocks = []    # (start line, end line, kind, text, table id)
        self.code = []      # fenced code blocks, without the fence lines
        self.code_at = []   # the line each code block opens on
        self.headings = []  # (line, text) for every heading
        self.prose = []     # every line outside code blocks
        self.sections = []  # [start line, heading, chars]
        self.chars = 0      # non-space characters outside code blocks
        self.lines = 0      # non-blank lines outside code blocks


def parse(text):
    """Split Markdown into prose blocks: paragraph, list item, table row. Code is kept apart."""
    doc = Doc()
    lines = text.split("\n")
    first = 0
    stripped = [l.strip() for l in lines]
    if stripped and stripped[0] == "---" and "---" in stripped[1:]:  # front matter
        first = stripped[1:].index("---") + 2
    buf, start, fence, code, table, in_table, fence_line = [], 0, None, [], 0, False, 0

    def flush():
        nonlocal buf
        if buf:
            doc.blocks.append((start, start + len(buf) - 1, "p", " ".join(buf), 0))
        buf = []

    for i, raw in enumerate(lines[first:], first + 1):
        m = FENCE.match(raw)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and raw.strip() == m.group(1):
                doc.code.append("\n".join(code))
                doc.code_at.append(fence_line)
                fence = None
            else:
                code.append(raw.rstrip())
            continue
        if m:
            flush()
            fence, code, in_table, fence_line = m.group(1), [], False, i
            continue
        s = re.sub(r"^\s*(?:>\s?)+", "", raw).strip()
        if not s:
            flush()
            in_table = False
            continue
        size = len(re.sub(r"\s", "", s))
        doc.lines += 1
        doc.chars += size
        doc.prose.append(s)
        h = HEADING.match(raw)
        if h:
            doc.headings.append((i, s))
        if h and (len(h.group(1)) <= 2 or not doc.sections):
            doc.sections.append([i, s, 0])
        elif not doc.sections:
            doc.sections.append([i, "(before the first heading)", 0])
        doc.sections[-1][2] += size
        if h or RULE.match(s):
            flush()
            in_table = False
        elif s.startswith("|"):
            flush()
            if not in_table:
                table, in_table = table + 1, True
            if not TABLE_RULE.match(s):
                doc.blocks.append((i, i, "row", s, table))
        else:
            in_table = False
            if ITEM.match(s):
                flush()
            if not buf:
                start = i
            buf.append(s)
    flush()
    if fence:
        doc.code.append("\n".join(code))
        doc.code_at.append(fence_line)
    return doc


def flat(text):
    """For matching exact words: no spaces, thousands separators, backticks or bold marks, lower case."""
    return re.sub(r"[\s*`]+", "", re.sub(r"(?<=\d),(?=\d{3})", "", text)).lower()


def units(doc):
    """Every place a fact can sit, in reading order: (line, kind, flattened text)."""
    out = [(b[0], "row" if b[2] == "row" else "text", flat(b[3])) for b in doc.blocks]
    out += [(line, "heading", flat(text)) for line, text in doc.headings]
    out += [(line, "code", flat(code)) for line, code in zip(doc.code_at, doc.code)]
    return sorted(out)


def norm(text):
    return re.sub(r"[^0-9a-z가-힣]+", "", URL.sub(" ", text).lower())


def grams(text, n=3):
    """Character n-grams: they match across particles and endings without a morphological analyser."""
    t = norm(text)
    return {t[k:k + n] for k in range(len(t) - n + 1)}


def anchors(text, words=True):
    t = URL.sub(" ", text)
    found = set(TICK.findall(t)) | set(NUM.findall(t))
    return found | set(WORD.findall(TICK.sub(" ", t))) if words else found


def candidates(doc, min_len=16):
    """Pairs of blocks where much of the shorter one reappears in the other, best first."""
    body = URL.sub(" ", " ".join(b[3] for b in doc.blocks))
    # In a Korean document an English word is a term (Langfuse, JSONL); in an English one it is just a word.
    korean = len(re.findall(r"[가-힣]", body)) >= len(re.findall(r"[A-Za-z]", body))
    feats = [(b, grams(b[3]), anchors(b[3], korean)) for b in doc.blocks if len(norm(b[3])) >= min_len]
    n = len(feats)
    df = Counter(g for _, gs, _ in feats for g in gs)
    adf = Counter(a for _, _, names in feats for a in names)
    idf = lambda count: math.log(1 + n / count)  # smoothed, so a three-block document still scores
    weight = [sum(idf(df[g]) for g in gs) for _, gs, _ in feats]
    rare = max(5, n // 40)  # a name found all over the document does not identify one fact
    out = []
    for i in range(n):  # shortcut: compares every pair, slow past a few thousand blocks; index rare n-grams then
        bi, gi, ai = feats[i]
        for j in range(i + 1, n):
            bj, gj, aj = feats[j]
            if bi[4] and bi[4] == bj[4]:
                continue  # rows of one table share its wording by design
            shared = gi & gj
            if len(shared) < 8:
                continue
            cont = sum(idf(df[g]) for g in shared) / min(weight[i], weight[j])
            names = sorted((a for a in ai & aj if adf[a] <= rare), key=lambda a: adf[a])
            bonus = sum(idf(adf[a]) for a in names)
            if cont >= 0.35 or (cont >= 0.2 and bonus >= 6):
                out.append((cont + 0.03 * min(bonus, 10), bi, bj, names))
    return sorted(out, key=lambda p: -p[0])


def number_sites(doc):
    """Each number that carries a unit: (block, value, unit, wording before, wording after)."""
    out = []
    for b in doc.blocks:
        text = URL.sub(" ", b[3])
        for m in NUM.finditer(text):
            token = m.group(0)
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", token):
                value, unit = token, "date"
            else:
                head = re.match(r"\$?\s?\d+(?:[.,]\d+)*", token)
                value, unit = head.group(0).replace(",", "").strip(), token[head.end():].strip()
                if token.startswith("$"):
                    value, unit = value.lstrip("$ "), "$"
                if not unit or "월" in unit:
                    continue  # a bare decimal is usually a section number; "3월 5일" is one date, not two numbers
            out.append((b, value, unit, norm(text[:m.start()])[-6:], norm(text[m.end():])[:6]))
    return out


def common(a, b):
    """Length of the longest run of two or more characters found in both strings."""
    best = 0
    for i in range(len(a)):
        for j in range(i + max(best, 1) + 1, len(a) + 1):
            if a[i:j] not in b:
                break
            best = j - i
    return best


def conflicts(doc):
    """Pairs of places that give a different number for what looks like the same thing, best first.

    One pair for each pair of values: (score, block, value, block, value, unit). Two places
    qualify when they share wording next to the number and also name the same rare thing
    (a backticked name or a term), or when the wording around the number is nearly the same.
    A disagreement that shares neither is for the reader to notice.
    """
    names = {id(b): {a for a in anchors(b[3]) if not NUM.fullmatch(a)} for b in doc.blocks}
    count = Counter(a for found in names.values() for a in found)
    rare = max(8, len(doc.blocks) // 100)
    by_unit, said = defaultdict(list), defaultdict(set)
    for site in number_sites(doc):
        by_unit[site[2]].append(site)
        said[id(site[0])].add((site[1], site[2]))
    best = {}
    for unit, sites in by_unit.items():
        for i, (ba, va, _, pa, na) in enumerate(sites):
            for bb, vb, _, pb, nb in sites[i + 1:]:
                if va == vb or ba is bb or (ba[4] and ba[4] == bb[4]):
                    continue  # one block or one table lists different values by design
                if (va, unit) in said[id(bb)] or (vb, unit) in said[id(ba)]:
                    continue  # both places give both numbers, so they are two things, not one
                low, high = sorted((float(va), float(vb))) if unit != "date" else (1, 1)
                if low > 0 and high / low > 10:
                    continue  # values that far apart are two different limits, not one thing written twice
                wording = common(pa, pb) + common(na, nb)
                same_thing = any(count[a] <= rare for a in names[id(ba)] & names[id(bb)])
                if not (same_thing and wording >= 2) and wording < 8:
                    continue
                score = wording + (100 if same_thing else 0)
                key = (unit, frozenset((va, vb)))
                if score > best.get(key, (0,))[0]:
                    best[key] = (score, ba, va, bb, vb, unit)
    return sorted(best.values(), key=lambda c: (-c[0], c[1][0]))


KEPT, TRACE = 0.6, 0.35  # share of a block's weighted wording found in the output


def cover(orig, texts):
    """For each original block: (block, share found in texts[0], share found in all texts)."""
    blocks = [(b, grams(b[3])) for b in orig.blocks if len(norm(b[3])) >= 16]
    n = len(blocks)
    df = Counter(g for _, gs in blocks for g in gs)
    idf = lambda g: math.log(1 + n / df[g])
    found = [grams(" ".join(parse(t).prose)) for t in texts]
    everywhere = set().union(*found)
    out = []
    for b, gs in blocks:
        total = sum(idf(g) for g in gs)
        share = lambda pool: sum(idf(g) for g in gs if g in pool) / total
        out.append((b, share(found[0]), share(everywhere)))
    return out


def classify(rows):
    """kept / short (partly there) / moved (only with a second output file, evals/coverage.py) / gone."""
    result = {"kept": [], "short": [], "moved": [], "gone": []}
    for b, in_main, in_all in rows:
        if in_main >= KEPT:
            result["kept"].append((b, in_main))
        elif in_all >= KEPT:
            result["moved"].append((b, in_all))
        elif in_all >= TRACE:
            result["short"].append((b, in_all))
        else:
            result["gone"].append((b, in_all))
    return result


def loc(block):
    return f"L{block[0]}" if block[0] == block[1] else f"L{block[0]}-{block[1]}"


def snippet(block, width=110):
    return re.sub(r"\s+", " ", URL.sub("", block[3]))[:width]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    top = None  # every group by default: in the trial run, groups past the 40th still held real repeats
    if "--top" in args:
        k = args.index("--top")
        top = int(args[k + 1])
        del args[k:k + 2]
    if len(args) != 1 or args[0].startswith("-"):
        sys.exit(__doc__)
    try:
        doc = parse(read(args[0]))
    except OSError as e:
        sys.exit(f"cannot read {args[0]}: {e.strerror}")
    print(f"size: {doc.chars:,} chars in {doc.lines:,} lines outside code blocks")
    code = sum(len(re.sub(r"\s", "", c)) for c in doc.code)
    rows = sum(len(re.sub(r"\s", "", b[3])) for b in doc.blocks if b[2] == "row")
    print(f"tables and code blocks: {round(100 * (rows + code) / max(doc.chars + code, 1))}% of all characters "
          f"({rows:,} in table rows, {code:,} in {len(doc.code)} code blocks)")
    print("sections (start line, chars, share):")
    for line, title, size in doc.sections:
        print(f"  L{line:<5}{size:>8,} {round(100 * size / max(doc.chars, 1)):>3}%  {title[:60]}")

    pairs = candidates(doc)
    degree = Counter(b[0] for p in pairs for b in (p[1], p[2]))
    groups, used = [], set()
    for k, p in enumerate(pairs):  # group pairs around the block that has the most of them
        if k in used:
            continue
        hub = p[1] if degree[p[1][0]] >= degree[p[2][0]] else p[2]
        members = [(q, r) for q, r in enumerate(pairs) if q not in used and hub in (r[1], r[2])]
        used.update(q for q, _ in members)
        groups.append((hub, [r for _, r in members]))
    print(f"duplicate candidates: {len(pairs)} pairs in {len(groups)} groups, best first"
          + (f" (showing {top})" if top is not None and len(groups) > top else ""))
    for k, (hub, members) in enumerate(groups[:top], 1):
        print(f"[{k}] {loc(hub)} {hub[2]}: {snippet(hub)}")
        for score, a, b, names in members:
            other = b if a is hub else a
            shared = f"  | shared: {', '.join(names[:4])}" if names else ""
            print(f"    {score:.2f} {loc(other)} {other[2]}: {snippet(other)}{shared}")
    report_conflicts(doc, top)


def report_conflicts(doc, top):
    found, most = conflicts(doc), min(top or 40, 40)
    print(f"conflict candidates: {len(found)} (the same wording around a different number), best first"
          + (f" (showing {most})" if len(found) > most else ""))
    for _, a, va, b, vb, unit in found[:most]:
        unit = "" if unit == "date" else unit
        print(f"  {va}{unit} at {loc(a)} vs {vb}{unit} at {loc(b)}")
        print(f"      {loc(a)}: {snippet(a, 90)}")
        print(f"      {loc(b)}: {snippet(b, 90)}")


if __name__ == "__main__":
    main()
