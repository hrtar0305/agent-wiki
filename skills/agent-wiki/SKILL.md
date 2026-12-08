---
name: agent-wiki
description: Organises a project's agent-written documents (plans, investigation reports, handoffs, progress reports, postmortems) into a small wiki that coding agents read before working, so a fresh agent finds the decisions, their reasons, rejected options, failed attempts, warnings and current values without loading every document, and does not repeat a recorded mistake. The documents stay as they are; every wiki item points to the source lines it comes from, and a script checks that no decision or warning line is left out and nothing is invented. Use when the user wants agent documents organised for agents, a wiki or index built from docs, a new document added to such a wiki, or complains that agents forget past decisions, repeat failed approaches, or that the docs no longer fit in context. Korean triggers include "에이전트용으로 문서 정리해줘", "문서 위키 만들어줘", "LLM wiki", "이 문서 위키에 반영해줘", "에이전트가 예전 결정을 자꾸 잊어", "같은 실수를 반복해", "문서가 너무 많아서 컨텍스트에 안 들어가".
argument-hint: "[<docs folder or files>] [--wiki <folder>]"
---

# A wiki of a project's documents, for agents

Coding agents leave documents behind: plans, investigation reports, handoffs, postmortems. Each keeps everything in the order it was worked out, and together they grow past what an agent can load. A summary loses decisions, and an agent that never saw a decision repeats the mistake it prevented. Build a wiki beside the documents instead: one page per topic that holds, in a few lines each, every decision with its reason, every option not taken, every failed attempt, every warning and what holds now, each item pointing to the source lines. An agent reads the index, opens one or two pages, and follows a pointer when it needs the detail. The documents are never edited: they are the record.

## Time budget
Adding one 25,000-character document: about 3 minutes. A first build over many documents: about 2 minutes per document. Read each source once, write each page once, run the script, fix what it lists in one pass, run it once more and stop.

## Scripts
`scripts/lint.py` next to this file (`${CLAUDE_SKILL_DIR}/scripts`). Run it with `python`, or `python3` where that is its name, from the repository root, since pointers are paths from there.

## 1. Sources and the wiki folder
- Sources: the folder or files the user names; otherwise the Markdown documents agents wrote (plans, reports, handoffs, notes), usually under `docs/`. Not READMEs, changelogs or code docs a person maintains, unless the user names them.
- Wiki folder: the one the user names, or `wiki/` inside the sources folder (`docs/wiki/`). When it already exists, this is an update: read `index.md` and the pages the new sources touch, and change only those.
- Run `lint.py <wiki> <sources>` first. Its `line not cited` list is every source line that gives a decision, a reason, a rejected option, a change, a warning, an open question, an owner or a deadline. Each one ends up cited by an item.

## 2. Topics
Read the sources, oldest first (by the date a document gives, or its file date). Pick topics by what an agent works on: a feature, a component, a data store, an external service, a process such as releases. A topic is not a source document: one plan feeds several pages, and one page draws on every document that touched its subject. Name pages in short lower-case English (`export.md`, `tracking.md`, `payment-webhook.md`).

## 3. Write the pages
One page per topic, at most 8,000 characters; split a larger one by subtopic. Write in the sources' language. Each item is one to three lines: what holds, then why, copying the source's own names, numbers, dates, commands and reasons, then its pointer. Write for an agent that will act on it: plain statements, no story of how it was found, no tables unless the source's own table is the clearest form.

```markdown
# 세션 저장소

Redis로 옮기는 중. 2027-01-12 인계 기준 2단계(읽기 전환)까지 끝남. [src: docs/session-handoff.md:5-9]

## 지금 정해진 것
- 만료는 마지막 요청 시각부터 30분. 로그인 시각부터 재면 오래 열어 둔 탭이 작업 중에 풀리기 때문. [src: docs/session-plan.md:41-44]
- Redis에 닿지 않으면 DB로 넘어가지 않고 503(`ERR_SESSION_BACKEND`). 넘어가면 두 저장소의 세션이 어긋남. [src: docs/session-plan.md:88-90]

## 하지 말 것
- 세션을 한 번에 옮기는 일괄 이전: 스테이징에서 40분 동안 로그인이 막혀 되돌림(2027-01-08). 지금은 사용자 단위로 나눠 옮김. [src: docs/session-handoff.md:31-38]
- Memcached: 재시작하면 세션이 모두 사라져서 기각. [src: docs/session-plan.md:52-55]

## 주의
- 비교 배치(`npm run compare:sessions`)가 사흘 연속 0건이어야 3단계로 넘어감. [src: docs/session-plan.md:120-122]

## 열린 질문
- 관리자 세션도 30분인가: 윤가은 님, 2027-01-20까지. [src: docs/session-handoff.md:60]

## 바뀐 것
- 2027-01-12: 키 접두어 `sess:` → `s2:` (클러스터 이전 때 충돌). [src: docs/session-plan.md:70, docs/session-handoff.md:44-46]

## 값과 위치
- 설정: `SESSION_TTL_MINUTES` = 30 [src: docs/session-plan.md:150]
- 담당: 윤가은 님(백엔드) [src: docs/session-plan.md:12]

## 원본
- docs/session-plan.md (2026-12-20, 이전 계획서) [src: docs/session-plan.md]
- docs/session-handoff.md (2027-01-12, 구현 인계) [src: docs/session-handoff.md]
```

The sections, each only when it has items:
- **The opening line**: what the topic is and where it stands now, with the date of the latest source.
- **지금 정해진 것**: decisions in force, each with its reason; a rejected option goes in the same item ("X 대신 Y: …") or under 하지 말 것.
- **하지 말 것**: failed attempts (what was tried, what happened, with the source's number, what replaced it) and rejected options an agent might reach for again. This section is why the wiki exists: an agent that does not see it repeats the attempt.
- **주의**: warnings, limits, unverified claims (keep the source's mark, such as `확인 안 됨`).
- **열린 질문**: with owner and date. When a later source answers one, move it to 지금 정해진 것 with who decided and when.
- **바뀐 것**: a value or decision a later source changed: date, old → new, why, pointers to both. A later document that simply states a different value counts: the later source holds, and the old value stays here. When the dates do not tell which holds, put both under 주의 as `확인 필요`.
- **값과 위치**: settings, commands, files, owners, deadlines as `이름: 값`.
- **원본**: each source that feeds the page, with its date and kind, as a whole-file pointer.

**Pointers.** `[src: <path>:<first>-<last>]` with the path from the repository root and the lines that say it; several in one bracket are separated by commas (`[src: docs/a.md:3-5, 9-12, docs/b.md:40]`). A pointer covers a line only when it spans at most 30 lines, so cite the lines, not the section.

**Never invent.** Every value, name and reason comes from a source, written as the source writes it. A reason the source does not give is left out, not supplied.

## 4. Index and log
`index.md`, at most 4,000 characters, is what every agent reads first:

```markdown
# 문서 위키

작업 전에 아래에서 주제를 골라 그 문서만 읽습니다. `[src: 파일:줄]`은 근거가 있는 원본 줄입니다.

## 주제
- [세션 저장소](session-store.md): Redis 이전. 2단계까지 끝남, 일괄 이전은 실패해서 사용자 단위로 옮김.

## 원본 문서 (오래된 순)
- 2026-12-20 docs/session-plan.md: 이전 계획서 → session-store.md, release.md
```

Each topic line says what an agent would look for there, including the 하지 말 것 that matters most. `log.md` gets one line per run, newest last: `- 2027-01-12 반영: docs/session-handoff.md → session-store.md, release.md`.

## 5. Check
Run `lint.py <wiki> <sources>`. Fix every MUST FIX in one pass:
- `line not cited`: add an item for the line's decision, reason or warning, or add the line to the pointer of the item that already says it.
- `not in sources`: copy the source's value, or delete the claim.
- `bad pointer`, `source not cited`, `index`, `page too long`: fix the path or range, cite the source, link the page, split the page.

Of the CUES, act on `values that differ [ONE SHOWN]`: when the two lines are about one thing, the page gives the other value too, under 바뀐 것 (a later source changed it) or 주의 (`확인 필요`). `cited, not said` means an item cites a line without saying what it says: write the line's point into the item. Run the script once more and stop.

## 6. Report
At most five lines, in the user's language:
```
위키: docs/wiki/ (주제 4개, 색인 2,900자, 문서 합계 21,400자) / 원본 3개, 64,200자
반영: docs/session-handoff.md → session-store.md, release.md
바뀐 것 2, 하지 말 것 5, 열린 질문 3 / 확인 필요: 키 접두어가 원본 두 곳에서 다름
검사: MUST FIX 0, 남은 단서 3
```

When the wiki is new, give the user the lines to add to the project's `CLAUDE.md` or `AGENTS.md`, and add them only when the user agrees:
```markdown
## 프로젝트 문서
작업을 시작하기 전에 docs/wiki/index.md를 읽고, 다루는 주제의 문서를 엽니다. '하지 말 것'에 있는 방법은 새 근거 없이 다시 시도하지 않습니다. 계획서, 보고서, 인계 문서를 새로 쓰면 agent-wiki로 위키에 반영합니다.
```
