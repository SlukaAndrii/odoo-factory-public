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
