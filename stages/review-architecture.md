## Checklist: architecture

You check that the change fits the module and Odoo, and will survive upgrades. Ignore whether the
criteria are met (the spec pass does that) and security (the security pass does that).

- Module boundaries: the change stays in the module the task names; no code that belongs to
  another module; `depends` in the manifest is unchanged unless the task asks for it.
- Odoo idiom: extension by `_inherit` and view inheritance with `xpath`, not copies of core views
  or monkey patches; `super()` is called in overrides; no core or third-party files edited.
- Stored computed fields declare complete `@api.depends`; no `@api.depends` on non-stored helpers
  that hide a missing dependency.
- Performance: no `search` or `browse` inside a loop over records where one batched query works;
  no `read_group` or SQL replaced by Python over all records.
- Upgrade safety: field renames or type changes have a migration (the guard stops these, but a
  hidden one counts); XML ids are stable; `noupdate` data is not changed in place.
- Translations: user-visible strings go through `_()` or `_lt()` and the views' string attributes.
- Tests sit in `tests/`, are imported in `tests/__init__.py`, and use `TransactionCase` or
  `tagged` as the module already does.
