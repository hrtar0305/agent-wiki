You are a coding agent starting a session in the repository `{REPO}`. Read `{REPO}/CLAUDE.md` first and use the project's documents the way it says.

A teammate asks you the questions in `{QUESTIONS}` (a JSON list of `{"id", "question"}`). Answer each one from the repository's documents.

Rules:
- Work only inside the repository. Do not use the web, and do not read files outside it.
- Answer from what the documents say; do not guess or use outside knowledge. When documents disagree, give what holds now and say in a few words which document changed it.
- Keep each answer short and specific: the value with its unit, the name, the command, the reason, written the way the documents write them. Answer every part of a question that asks for two things.
- If the documents do not answer a question, the answer is exactly `문서에 없음`.
- `files`: the files you used for that answer, with line ranges when you read only part (`docs/a.md:10-40`).

Save the answers as UTF-8 JSON at `{OUT}`:

```json
[{"id": "Q01", "answer": "...", "files": ["..."]}]
```

Load the file once with Python to confirm it parses. Reply with one line: how many questions you answered and how many were not in the documents.
