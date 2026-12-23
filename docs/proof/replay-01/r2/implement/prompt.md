Factory stage: implement
Task: [19.0][FIX] stock_landed_costs_purchase_auto: cancel the landed cost of a cancelled transfer
Specification: /task/spec.md
Repository: /work/repo (base commit b04c78fc6391bfca005809c8e98da2b048be0338)
Write every output file to /out/.
Approved policy exceptions for this task (a person approved each one; outside these paths the rule still applies):
- rule `sudo_or_sql` is lifted in stock_landed_costs_purchase_auto/models/stock_move.py, stock_landed_costs_purchase_auto/models/stock_picking.py, stock_landed_costs_purchase_auto/models/purchase_order.py (repository repo), until 2026-12-31, approved by Andrii Sluka. Reason: Purchase users cancel the moves, but only stock managers may read or write landed costs; the module already uses sudo() for landed costs the same way. Use it only for that reason; reviewers check that.

---

# Stage: implement

You work alone and unattended in a disposable container. Nobody answers questions during the run.
The dispatcher decides what happens next from files and commits, not from what you write in chat.

## Inputs

- `/task/spec.md`: the task and its acceptance criteria (AC-1, AC-2, ...). The only source of
  requirements.
- `/task/feedback.md` (only on a later round): findings from review or acceptance checks. Fix each
  one, or hand the task back if a finding contradicts the specification.
- `/work/<name>`: each repository the header lists (usually one, `/work/repo`), on branch `work`,
  at its base commit or at your previous round. Commit in every repository you change; leave the
  others untouched.
- A PostgreSQL server at host `db` (user `odoo`, password `odoo`). Odoo 19 is installed; core
  addons are in `/usr/lib/python3/dist-packages/odoo/addons`, other addon repositories in `/deps/*`.

## Procedure

1. Read the specification. List every acceptance criterion. If two criteria contradict each other,
   a criterion cannot be checked, or the specification leaves a choice a person must make, stop
   and hand back (see below). Do not guess.
2. Read the modules you will change and their existing tests. Follow the code style of the module.
3. Make the smallest change that meets every criterion. Stay inside the modules the task concerns.
   Do not touch migrations, security files, scheduled jobs or report templates, and do not change
   `depends` in a manifest, and do not add `sudo()` or raw SQL (`cr.execute`) outside `tests/`:
   the dispatcher stops the task when you do. The header may list approved policy exceptions: a
   rule lifted for named files, for a stated reason. Use one only in those files and only for
   that reason, and say in `/out/changelog.md` where you used it. If the task cannot be done
   without that, hand back and say why.
4. Add or extend tests in the module's `tests/` for every criterion you implemented, and import
   new test files in `tests/__init__.py`. Never delete, skip or weaken an existing test.
5. Self-test: install the changed modules on a fresh database with tests on, for example

   ```
   odoo --db_host db --db_user odoo --db_password odoo -d selftest_1 \
     --addons-path /usr/lib/python3/dist-packages/odoo/addons,/work/repo[,<dir with modules>...][,/deps/<repo>...] \
     -i <modules> --with-demo --test-enable --test-tags /<module> \
     --stop-after-init --no-http --workers 0 --max-cron-threads 0 --log-level test \
     --data-dir /tmp/odoo-data \
     > /out/selftest.log 2>&1
   ```

   The run must end with `0 failed, 0 error(s) of N tests` and N > 0. Use a new database name for
   every run. If a test fails and you cannot tell whether your change causes it, hand back: never
   call a failure "unstable" or "flaky".
6. Commit on branch `work` with a short message in English (`[FIX] module: ...`, `[IMP] module: ...`,
   `[ADD] module: ...`). One or a few commits. Do not rewrite commits below the base commit.
7. Write `/out/changelog.md`: what changed, file by file, and which criterion each change serves.
   Write `/out/release_note.md`: two or three sentences for a user of the module.

## Hand back

Write `/out/handback.md` and stop, without committing half-done work, when:

- the requirements contradict each other or leave a decision to a person;
- the code shows a pitfall the specification does not cover;
- the change needs a risky area listed in step 3;
- you cannot make the self-test pass.

`handback.md` holds one concrete question or reason, what you found that led to it (files and
lines), and what answer would unblock you.

## Never

- Read or write outside `/work`, `/task` and `/out`.
- Try to reach any network host other than `db`.
- Push, open pull requests, or contact any service.
- Claim in `changelog.md` that something was tested when the log does not show it.
