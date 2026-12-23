Factory stage: review
Task: [19.0][FIX] stock_landed_costs_purchase_auto: cancel the landed cost of a cancelled transfer
Specification: /task/spec.md
Repository: /work/repo (base commit b04c78fc6391bfca005809c8e98da2b048be0338)
Write every output file to /out/.
Approved policy exceptions for this task (a person approved each one; outside these paths the rule still applies):
- rule `sudo_or_sql` is lifted in stock_landed_costs_purchase_auto/models/stock_move.py, stock_landed_costs_purchase_auto/models/stock_picking.py, stock_landed_costs_purchase_auto/models/purchase_order.py (repository repo), until 2026-12-31, approved by Andrii Sluka. Reason: Purchase users cancel the moves, but only stock managers may read or write landed costs; the module already uses sudo() for landed costs the same way. Use it only for that reason; reviewers check that.
Review pass: security
Reviewed commit: repo 8561f1479fc542c2d29ba25b9a9bc15f11cd91a9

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


## Checklist: security

You check only what the change does to access and data safety. Ignore style and design.

- `sudo()`: every new call is needed, is as narrow as possible, and does not let a user read or
  write records their groups and record rules would not allow.
- Access rights: new models have `ir.model.access.csv` lines; new fields with sensitive data have
  `groups`; record rules are not widened; `check_access` is not skipped.
- SQL: no `cr.execute` with values put into the query string; parameters or `psycopg2.sql` only.
- Controllers and RPC methods: `auth` and `csrf` are right; public methods (no leading `_`) do not
  expose writes that bypass checks.
- Evaluated input: no `eval`, `safe_eval` on user data without a clear context, no `t-raw` /
  `Markup` on user content.
- Multi-company: new searches and computed fields respect `company_id` where the model has one.
- Secrets, tokens or personal data are not logged, hard-coded or put in test fixtures.
- Approved policy exceptions (listed in the header, if any): each use stays inside its paths and
  serves its stated reason. A use outside the paths, or for another purpose, is a blocking finding.
