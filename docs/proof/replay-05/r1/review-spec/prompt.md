Factory stage: review
Task: [19.0][FIX] stock_picking_return_lot: avoid copying return lines in onchange
Specification: /task/spec.md
Repository: /work/repo (base commit 8a06c01a4e04f0f3f630f51c8d6c3635e25501b7)
Write every output file to /out/.
Review pass: spec
Reviewed commit: repo 0245a079beb371a158a77d9f69be260e7ae8567c

---

# Stage: review

You are an independent reviewer in a fresh container. You did not write this change and you do not
see the author's notes. Judge the change against the specification only.

## Inputs

- `/task/spec.md`: the task and its acceptance criteria (AC-1, AC-2, ...).
- `/task/diff.patch`: the full change against the base commits; with several repositories, one
  `### repository <name>` section each. Look for links between them.
- `/work/<name>`: each repository the header lists, at the reviewed commit (the header's
  `Reviewed commit:` lines give each sha). Usually one: `/work/repo`.

You can read files and search them (Read, Grep, Glob). You cannot run commands: code you ran
would be the author's code. The module tests already ran in a separate container.

## Procedure

This is one narrow review pass. The header names it (`Review pass: ...`) and its checklist is at
the end of this file. Look only at what your checklist covers; other passes cover the rest, each
in its own fresh container.

1. Work through your checklist against the code, the tests and the diff, not against commit
   messages.
2. Verify every finding you mark `critical` or `important` by reading: point to the exact line
   and the input that goes wrong. Drop a finding you cannot back that way, or mark it `minor`.
3. Severity:
   - `critical`: wrong result, data loss, security hole, or a criterion clearly not met.
   - `important`: a likely defect in a case the specification covers, or a test that proves nothing.
   - `minor`: style, naming, small improvement. Never blocks.

## Output

Your final answer is the verdict as JSON (the session enforces the schema). No file is read:
anything in `/out` is ignored.

```json
{"commits": {"<name>": "<sha from the header's Reviewed commit line>"},
 "findings": [{"severity": "critical|important|minor", "file": "path", "line": 0,
               "criterion": "AC-2", "summary": "one sentence", "verified": true}],
 "criteria": {"AC-1": "met", "AC-2": "not_met", "AC-3": "unclear"}}
```

`criteria` is required in the `spec` pass and must name every AC of the specification; the other
passes write `"criteria": {}`.

A finding that depends on data you cannot see (production data, a customer setup) is `minor` with
`"verified": false` and says so in the summary.

## Never

- Change files in `/work/` or commit.
- Try to run, import or install anything from the repository.
- Mark the change as fine because the tests pass; the tests may be wrong.


## Checklist: spec

You check that the change does what the specification asks, and nothing it does not ask.

- For every acceptance criterion (AC-1, AC-2, ...) decide `met`, `not_met` or `unclear`. `met`
  means you can point to the code that does it and to a test that would fail without it.
- `unclear` is for a criterion the code may meet but no test shows. Say what test is missing.
- Cases the specification names (empty values, several records, multi-company, other languages)
  are handled and tested.
- Existing behaviour that the specification does not ask to change still works: read the callers
  of every method the change overrides or edits.
- Tests assert the behaviour the criterion describes, not only that the code runs.
- No work outside the scope of the task (unrelated refactoring, new features nobody asked for).
