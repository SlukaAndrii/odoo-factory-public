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
