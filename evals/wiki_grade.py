"""Grade the find test of the agent-wiki skill. Standard library only.

usage: python wiki_grade.py <key.json> <arm>=<answers.json>[,<tasks folder>] ...

answers.json  [{"id", "answer", "files"}] from prompts in the trial (questions in key.json)
tasks folder  T01.md ... : the plan each fresh agent wrote for one task

A question passes when every `keys` pattern is in the answer and it is not marked absent; it is
STALE when a `stale` pattern matches and a key does not. A task plan is MUST when every `must`
pattern is in it, and BAD when a `bad` pattern matches; read the BAD plans, since a good plan may
name the failed attempt only to rule it out. Patterns match after spaces and thousands separators
are dropped and case is folded, as in facts.py.
"""
import io
import json
import os
import re
import sys

NONE = re.compile(r"문서에\s*없")


def squash(text):
    return re.sub(r"\s+", "", re.sub(r"(?<=\d),(?=\d{3})", "", text)).lower()


def hits(patterns, text):
    return [bool(re.search(squash(p), text, re.I)) for p in patterns]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    key = json.load(io.open(sys.argv[1], encoding="utf-8"))
    arms = [a.split("=", 1) for a in sys.argv[2:]]
    rows, totals = {q["id"]: [q["kind"]] for q in key["questions"]}, []
    for name, spec in arms:
        answers_path, _, tasks_dir = spec.partition(",")
        got = {a["id"]: a for a in json.load(io.open(answers_path, encoding="utf-8-sig"))} if answers_path else {}
        ok = stale = 0
        for q in key["questions"]:
            text = squash(got.get(q["id"], {}).get("answer", ""))
            if not text or NONE.search(text):
                mark = "-"
            elif all(hits(q["keys"], text)):
                mark, ok = "O", ok + 1
            elif q["stale"] and any(hits(q["stale"], text)):
                mark, stale = "S", stale + 1
            else:
                mark = "X"
            rows[q["id"]].append(mark)
        line = f"{name}: questions {ok}/{len(key['questions'])} (stale {stale})"
        if tasks_dir:
            marks = []
            for t in key["tasks"]:
                path = os.path.join(tasks_dir, f"{t['id']}.md")
                plan = squash(io.open(path, encoding="utf-8").read()) if os.path.exists(path) else ""
                marks.append(f"{t['id']}:" + ("missing" if not plan else
                             ("MUST" if all(hits(t["must"], plan)) else "must?") + ("+BAD" if any(hits(t["bad"], plan)) else "")))
            line += " | tasks " + " ".join(marks)
        totals.append(line)
    print("id    kind      " + " ".join(f"{n[:8]:>8}" for n, _ in arms))
    for qid, (kind, *marks) in rows.items():
        print(f"{qid:<6}{kind:<10}" + " ".join(f"{m:>8}" for m in marks))
    print("\n".join(totals))


if __name__ == "__main__":
    main()
