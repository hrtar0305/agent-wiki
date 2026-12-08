"""Check an agent wiki against the documents it was built from. Standard library only.

usage: python lint.py <wiki-dir> <source file or folder> ...

Run it from the repository root: a pointer names a path from there. A folder means every .md file
under it, except the wiki folder. Run it before writing (the wiki folder may be missing) to get the
lines to cover, and again after writing.

A pointer is [src: <path>:<first>-<last>], or [src: <path>] for a whole file; several go in one
bracket separated by commas, and a range alone reuses the path before it ([src: a.md:3-5, 9-12]).

MUST FIX
  bad pointer       the file is not one of the sources, or the range is outside it
  source not cited  no page points into a source
  line not cited    a source line that gives a decision, a reason, a rejected option, a change, a
                    warning, an open question, an owner or a deadline, and no pointer of at most
                    30 lines covers it
  not in sources    a number, a date or a `name` in the wiki that no source has
  index             a page index.md does not link, a link to a missing page, index.md too long
  page too long     a page over 8,000 characters (index.md over 4,000)
CUES
  values that differ  two source places give a different value for what may be one thing (worded
                      alike, or in two sources after the same five or more characters: a later
                      document may change a value without saying so); ONE SHOWN when the wiki
                      gives only one of the two
  cited, not said     a covered line that the item citing it shares little wording with
"""
import io
import os
import re
import sys
from collections import defaultdict

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scan import Doc, FENCE, HEADING, TABLE_RULE, common, conflicts, flat, grams, number_sites, parse  # noqa: E402

# ponytail: scan.py is a copy of skills/no-tmi/scripts/scan.py from github.com/hrtar0305/no-tmi (2026-12-08), so this
# skill installs alone; a fix to the parser in either copy belongs in both.
POINTER = re.compile(r"\[src:\s*([^\]]*)\]")
ENTRY = re.compile(r"^\s*(?:([^:\s][^:]*?\.md)(?::(\d+)(?:-(\d+))?)?|(\d+)(?:-(\d+))?)\s*$")
# Wording of a line an agent must not lose: a reason or a choice, and a warning, an open question,
# an owner, a deadline or an unverified claim (the same patterns as no-tmi's old check.py).
REASON = re.compile(
    r"기 위해|기 위한|위해서|때문|므로|라서|탓에|보지 않는다|보지 않음|쓰지 않는다|쓰지 않음|쓰지 않기로|사용하지 않는다"
    r"|대신|제외|기각|로 정했|로 정한|로 정함|으로 정했|기로 했|기로 함|기로 한|않기로|채택|골랐|고른 |택했|택한|선택했"
    r"|결정했|로 결정|버렸|버린 |보류|미뤘|미룬|미룸|미루기로|뺐|뺀다|뺀 |바꿨|바뀌었|변경했|변경됐|되돌렸|롤백"
    r"|실패|안 됐|안 됨|효과가 없|검토했지만|검토했으나|고려했지만|생각했지만|후보였|이유(?:는|:|로|다|이다)|좁혔|따랐|판단했"
    r"|결론(?:은|:|으로)|(?:처음|초안|원래|당초|이전에는)[^.]*(?:았|었|였|했)"
    r"|\b(?:because|instead|rather than|so that|in order to|rejected|decided|chose|chosen|failed|reverted)\b", re.I)
WATCH = re.compile(r"경고|주의|위험|금지|반드시|절대|안 된다|안 됩니다|하지 말|미정|미해결|정해지지|확인 필요|확인 안|확인하지"
                   r"|미확인|미검증|검증하지|가정|마감|기한|담당|TODO|❓|⚠")
DECISION_TABLE = re.compile(r"결정|이유|근거|대안|선택|제외|기각|decision|reason|rationale|alternative", re.I)
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
TICK = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")
NARROW = 30        # lines a pointer may span and still count as saying where a line's decision is
INDEX_MAX = 4000   # non-space characters of index.md: an agent reads it before every task
PAGE_MAX = 8000    # non-space characters of a page: one or two pages fit beside the work
SAID = 0.2         # share of a covered line's wording the citing item should carry


def read(path):
    return io.open(path, encoding="utf-8-sig").read()


def rel(path):
    return os.path.relpath(path).replace(os.sep, "/")


def size(text):
    return len(re.sub(r"\s", "", text))


def find_sources(args, wiki):
    out = []
    for arg in args:
        if os.path.isdir(arg):
            for root, dirs, files in os.walk(arg):
                dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                                 and os.path.abspath(os.path.join(root, d)) != wiki)
                out += [os.path.join(root, f) for f in sorted(files) if f.endswith(".md")]
        else:
            out.append(arg)
    return list(dict.fromkeys(rel(p) for p in out))


def must_keep(lines):
    """(line number, text) of each source line outside code blocks that gives a decision or a warning."""
    out, code, header = [], False, ""
    for i, raw in enumerate(lines, 1):
        if FENCE.match(raw):
            code = not code
            continue
        s = re.sub(r"^\s*(?:>\s?)+", "", raw).strip()
        if code or not s or HEADING.match(raw) or (i < len(lines) and TABLE_RULE.match(lines[i].strip())):
            continue  # a table's header row names columns; the rows under it are what is decided
        if TABLE_RULE.match(s):
            header = re.sub(r"^\s*(?:>\s?)+", "", lines[i - 2]) if i > 1 else ""
            continue
        row = s.startswith("|")
        if not row:
            header = ""
        if size(re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", s)) < 15 or s.endswith(":"):
            continue  # a lead-in such as "결정 이유:" says nothing of its own
        if REASON.search(s) or WATCH.search(s) or (row and header and DECISION_TABLE.search(header) and s != header.strip()):
            out.append((i, s))
    return out


def pointers(text):
    """(page line, path, first, last) for each pointer entry; first and last are None for a whole file,
    path is None for an entry that does not parse."""
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        for m in POINTER.finditer(TICK.sub(" ", line)):  # `[src: 파일:줄]` in code is an example, not a pointer
            path = None
            for part in re.split(r"[,;]\s*", m.group(1)):
                e = ENTRY.match(part)
                if not e or not (e.group(1) or path):
                    out.append((n, None, part.strip(), None))
                    continue
                path = e.group(1) or path
                first, last = (e.group(2), e.group(3)) if e.group(1) else (e.group(4), e.group(5))
                a = int(first) if first else None
                out.append((n, rel(path), a, int(last) if last else a))
    return out


def item_at(lines, n):
    """The wiki text a pointer on line n belongs to: its line, and the line before when the pointer stands alone."""
    here = POINTER.sub(" ", lines[n - 1])
    if size(here) < 10 and n > 1:
        here = POINTER.sub(" ", lines[n - 2]) + " " + here
    return here


def has_value(value, unit, text):
    v = re.escape(value) + ("" if unit == "date" else re.escape(flat(unit)))
    return re.search(r"(?<![\d.])" + v, text) is not None


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    wiki = os.path.abspath(sys.argv[1])
    srcs = find_sources(sys.argv[2:], wiki)
    if not srcs:
        sys.exit("no source .md files found")
    text = {p: read(p) for p in srcs}
    lines = {p: t.split("\n") for p, t in text.items()}
    pages = {}
    if os.path.isdir(wiki):
        pages = {f: read(os.path.join(wiki, f)) for f in sorted(os.listdir(wiki)) if f.endswith(".md")}
    must, cues = [], []

    # pointers
    covered, cited, said = defaultdict(set), set(), defaultdict(list)
    for name, body in pages.items():
        page_lines = body.split("\n")
        for n, path, a, b in pointers(body):
            where = f"{name}:{n}"
            if path is None:
                must.append(f"bad pointer {where}: [src: {a}] does not parse")
            elif path not in text:
                must.append(f"bad pointer {where}: {path} is not one of the sources")
            elif a is not None and not (1 <= a <= b <= len(lines[path])):
                must.append(f"bad pointer {where}: {path}:{a}-{b} is outside its {len(lines[path])} lines")
            else:
                cited.add(path)
                if a is not None and b - a < NARROW:
                    covered[path].update(range(a, b + 1))
                    item = item_at(page_lines, n)
                    for k in range(a, b + 1):
                        said[(path, k)].append(item)
    for p in srcs:
        if p not in cited:
            must.append(f"source not cited: {p}")

    # decision and warning lines no narrow pointer covers; covered ones the citing item barely mentions
    todo, faint = defaultdict(list), []
    for p in srcs:
        for k, s in must_keep(lines[p]):
            if k not in covered[p]:
                todo[p].append((k, s))
                continue
            g = grams(s)
            if g and max(len(g & grams(item)) / len(g) for item in said[(p, k)]) < SAID:
                faint.append(f"{p}:{k}  {s[:110]}")
    total = sum(len(v) for v in todo.values())
    if total:
        must.append(f"line not cited: {total} lines that give a decision, a reason or a warning, by source")
        for p, found in todo.items():
            must.append(f"  {p}: {len(found)}")
            must += [f"    {k}: {s[:110]}" for k, s in found]

    # numbers, dates and names the sources do not have
    every = "\n".join(text.values())
    nums = {n.replace(",", "") for n in NUMBER.findall(every)}
    dates, names = set(DATE.findall(every)), flat(every)
    known = set(pages) | {os.path.basename(p) for p in srcs} | set(srcs)
    for name, body in pages.items():
        plain = LINK.sub("]", POINTER.sub(" ", body))
        for d in sorted(set(DATE.findall(plain)) - dates):
            must.append(f"not in sources {name}: date {d}")
        bare = DATE.sub(" ", TICK.sub(" ", plain))
        for n in sorted({x.replace(",", "") for x in NUMBER.findall(bare)} - nums):
            must.append(f"not in sources {name}: number {n}")
        for t in sorted(set(TICK.findall(plain))):
            if t not in known and flat(t) not in names:
                must.append(f"not in sources {name}: `{t}`")

    # index and sizes
    index = pages.get("index.md")
    if pages and index is None:
        must.append("index: index.md is missing")
    if index is not None:
        linked = {os.path.basename(x) for x in LINK.findall(index)}
        for name in sorted(set(pages) - {"index.md", "log.md"} - linked):
            must.append(f"index: index.md does not link {name}")
        for name in sorted(linked - set(pages)):
            must.append(f"index: index.md links {name}, which is not in the wiki")
    for name, body in pages.items():
        limit = INDEX_MAX if name == "index.md" else PAGE_MAX
        if name != "log.md" and size(body) > limit:
            must.append(f"page too long {name}: {size(body):,} chars (limit {limit:,}): split it by topic")

    # values two source places give differently
    combo, origin, sites = Doc(), {}, []
    for t, p in enumerate(srcs):
        doc = parse(text[p])
        sites += [(p, site) for site in number_sites(doc)]
        for b in doc.blocks:
            nb = (b[0], b[1], b[2], b[3], b[4] + 10000 * (t + 1) if b[4] else 0)
            combo.blocks.append(nb)
            origin[id(nb)] = p
    pairs = {(origin[id(ba)], ba[0], va, origin[id(bb)], bb[0], vb, unit) for _, ba, va, bb, vb, unit in conflicts(combo)}
    for i, (pa, a) in enumerate(sites):  # a value one source changes and another still gives
        for pb, b in sites[i + 1:]:
            if pa == pb or a[2] != b[2] or a[1] == b[1] or common(a[3], b[3]) < 5:
                continue
            if a[2] != "date":
                low, high = sorted((float(a[1]), float(b[1])))
                if low > 0 and high / low > 10:
                    continue
            pairs.add((pa, a[0][0], a[1], pb, b[0][0], b[1], a[2]))
    wflat = flat(" ".join(POINTER.sub(" ", b) for b in pages.values()))
    for fa, la, va, fb, lb, vb, unit in sorted(pairs):
        shown = [has_value(v, unit, wflat) for v in (va, vb)]
        tag = "ONE SHOWN" if sum(shown) == 1 else "both" if all(shown) else "neither"
        u = "" if unit == "date" else unit
        cues.append(f"values that differ [{tag}]: {fa}:{la} {va}{u} / {fb}:{lb} {vb}{u}")
    cues += [f"cited, not said: {f}" for f in faint]

    print(f"sources: {len(srcs)} files, {sum(size(t) for t in text.values()):,} chars | wiki: "
          f"{len(pages)} files, {sum(size(b) for b in pages.values()):,} chars"
          + (f" (index.md {size(index):,})" if index is not None else ""))
    print(f"MUST FIX ({sum(1 for m in must if not m.startswith(' '))})" if must else "MUST FIX: none")
    print("\n".join(f"  {m}" for m in must))
    print(f"CUES ({len(cues)})" if cues else "CUES: none")
    print("\n".join(f"  {c}" for c in cues))
    sys.exit(1 if must else 0)


if __name__ == "__main__":
    main()
