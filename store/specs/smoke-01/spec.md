# smoke_note: word count of a note

Module `smoke_note` has the model `smoke.note` with `name` (Char) and `body` (Text).
Add a word count of the body.

## Acceptance criteria

- AC-1: `smoke.note` has a stored integer field `word_count` with the label "Word Count".
- AC-2: `word_count` equals the number of whitespace-separated words in `body`.
- AC-3: `word_count` is 0 when `body` is empty or not set.
- AC-4: `word_count` is recomputed when `body` is written.
- AC-5: The module has its own tests for the new field under `smoke_note/tests`.
