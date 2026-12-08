"""Check skills/agent-wiki/scripts/lint.py on small made-up wikis. Standard library only.

usage: python wiki_selftest.py
"""
import os
import subprocess
import sys
import tempfile

LINT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "agent-wiki", "scripts", "lint.py")
PLAN = """# 세션 저장소 이전 계획

- 만료는 마지막 요청 시각부터 30분으로 정했다. 로그인 시각부터 재면 오래 열어 둔 탭이 풀리기 때문이다.
- Memcached는 재시작하면 세션이 사라져서 제외했다.
- 키 형식은 `sess:<id>`이다.
""" + "\n".join(f"- 작업 {k}: 스크립트를 실행한다." for k in range(40)) + """
- 관리자 세션 만료는 미정이다. 윤가은 님이 2027-01-20까지 답한다.
"""
HANDOFF = """# 세션 이전 인계

- 일괄 이전은 스테이징에서 40분 동안 로그인이 막혀 되돌렸다.
- 만료는 마지막 요청 시각부터 45분이다.
"""
GOOD = """# 세션 저장소

## 지금 정해진 것
- 만료는 마지막 요청 시각부터 30분. 로그인 시각부터 재면 오래 열어 둔 탭이 풀리기 때문. [src: docs/plan.md:3]
- Memcached는 재시작하면 세션이 사라져서 제외. [src: docs/plan.md:4]

## 하지 말 것
- 일괄 이전: 스테이징에서 40분 동안 로그인이 막혀 되돌림. [src: docs/handoff.md:3]

## 바뀐 것
- 만료 30분 → 45분. [src: docs/plan.md:3, docs/handoff.md:4]

## 열린 질문
- 관리자 세션 만료: 윤가은 님, 2027-01-20까지. [src: docs/plan.md:46]

## 원본
- [src: docs/plan.md] [src: docs/handoff.md]
"""
INDEX = """# 문서 위키

각 항목 끝의 `[src: 파일:줄]`은 원본 줄입니다.

- [세션 저장소](session.md): Redis 이전.
"""
failures = []


def run(pages, sources=None):
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "docs", "wiki"))
        for name, text in (sources or {"plan.md": PLAN, "handoff.md": HANDOFF}).items():
            with open(os.path.join(root, "docs", name), "w", encoding="utf-8") as f:
                f.write(text)
        for name, text in pages.items():
            with open(os.path.join(root, "docs", "wiki", name), "w", encoding="utf-8") as f:
                f.write(text)
        out = subprocess.run([sys.executable, LINT, "docs/wiki", "docs"], cwd=root, capture_output=True,
                             text=True, encoding="utf-8")
        return out.returncode, out.stdout


def expect(name, cond, out=""):
    if not cond:
        failures.append(f"{name}\n{out}")
    print(("ok   " if cond else "FAIL ") + name)


code, out = run({})
expect("no wiki: both sources not cited", "source not cited: docs/plan.md" in out and "source not cited: docs/handoff.md" in out, out)
expect("no wiki: the decision, rejection, failure, change and open question lines are listed",
       all(f"      {k}: - " in out for k in (3, 4, 46)) and "      3: - 일괄" in out and "line not cited: 4 lines" in out, out)

code, out = run({"index.md": INDEX, "session.md": GOOD})
expect("a good wiki passes, and a pointer inside backticks is only an example", code == 0 and "MUST FIX: none" in out, out)
expect("a change both pages show is not ONE SHOWN", "ONE SHOWN" not in out, out)

code, out = run({"index.md": INDEX, "session.md": GOOD.replace("- 만료 30분 → 45분. [src: docs/plan.md:3, docs/handoff.md:4]",
                                                                "- 만료 45분. [src: docs/handoff.md:4]")
                 .replace("부터 30분.", "부터.")})
expect("a value the sources give differently and the wiki gives once is ONE SHOWN", "[ONE SHOWN]" in out, out)

code, out = run({"index.md": INDEX, "session.md": GOOD.replace("docs/plan.md:46", "docs/plan.md:5-46")})
expect("a pointer over 30 lines does not cover", "line not cited: 1 lines" in out and "46: - 관리자" in out, out)

code, out = run({"index.md": INDEX, "session.md": GOOD.replace("docs/plan.md:46", "docs/plan.md:460")
                 .replace("[src: docs/handoff.md:3]", "[src: docs/other.md:3]")})
expect("pointers outside the file or to an unknown file are bad",
       "460-460 is outside its" in out and "docs/other.md is not one of the sources" in out, out)

code, out = run({"index.md": INDEX, "session.md": GOOD.replace("40분", "50분").replace("2027-01-20", "2027-01-21")
                 + "- 키: `sess:<id>`, `s2:<id>`\n"})
expect("invented number, date and name are flagged; a kept name is not",
       "number 50" in out and "date 2027-01-21" in out and "`s2:<id>`" in out and "`sess:<id>`" not in out, out)

code, out = run({"index.md": INDEX.replace("(session.md)", "(sessions.md)"), "session.md": GOOD})
expect("an unlinked page and a link to a missing page are flagged",
       "does not link session.md" in out and "links sessions.md, which is not in the wiki" in out, out)

code, out = run({"index.md": INDEX, "session.md": GOOD.replace(
    "- Memcached는 재시작하면 세션이 사라져서 제외. [src: docs/plan.md:4]", "- 저장소 후보. [src: docs/plan.md:4]")})
expect("a line cited by an item that says none of it is a cue", "cited, not said: docs/plan.md:4" in out and code == 0, out)

code, out = run({"index.md": INDEX, "session.md": GOOD.replace("[src: docs/plan.md:3]", "[src: docs/plan.md:1, 3]")
                 + "- 백업: `backup-2027-01-20.tar`\n"}, {"plan.md": PLAN + "- `backup-2027-01-20.tar`에 있다.\n", "handoff.md": HANDOFF})
expect("a range after a comma reuses the path; a dated name the source has is kept",
       code == 0 and "bad pointer" not in out and "not in sources" not in out, out)

code, out = run({}, {"plan.md": "# 계획\n\n결정 이유:\n\n| 대안 | 제외 이유 |\n|---|---|\n| Memcached | 재시작하면 세션이 사라진다 |\n",
                     "handoff.md": HANDOFF})
expect("a table's header row and a bare lead-in are not lines to cite; the row under a decision header is",
       "      7: | Memcached" in out and "      5: |" not in out and "      3: 결정" not in out, out)

code, out = run({"index.md": INDEX, "session.md": GOOD + "x" * 8000})
expect("a page over 8,000 characters is flagged", "page too long session.md" in out, out)

print("\n\n".join(failures))
print(f"\n{'all passed' if not failures else str(len(failures)) + ' failed'}")
sys.exit(1 if failures else 0)
