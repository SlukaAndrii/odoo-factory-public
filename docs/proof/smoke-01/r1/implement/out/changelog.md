# Changelog

- `smoke_note/models/smoke_note.py`: added stored computed Integer field `word_count`
  (label "Word Count") on `smoke.note` (AC-1), computed by `_compute_word_count` as
  `len(body.split())`, i.e. whitespace-separated words (AC-2), 0 when `body` is empty or
  unset (AC-3), with `@api.depends("body")` so it is recomputed when `body` is written (AC-4).
- `smoke_note/tests/__init__.py`, `smoke_note/tests/test_word_count.py`: new tests covering
  the field definition, word counting with mixed whitespace, empty/unset/whitespace-only body,
  and recomputation on write (AC-5, and AC-1..AC-4).

Self-test: fresh database `selftest_1`, `-i smoke_note --test-tags /smoke_note`; log
(`/out/selftest.log`) ends with `0 failed, 0 error(s) of 4 tests`.
No policy exceptions used.
