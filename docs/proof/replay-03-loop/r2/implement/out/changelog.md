# Changelog — stock_move_position: sort moves by position as numbers (round 2)

Feedback fixed: `TestStockMovePosition.test_order_by_position_is_numeric` was missing/failing.
The previous candidate's `_order_field_to_sql` override dropped the sort direction, so
`order="position desc"` still sorted ascending.

- `stock_move_position/models/stock_move.py` (AC-1, AC-2): `_order_field_to_sql` for `position`
  now emits `LPAD(position, 10, '0') <direction> <nulls>` (direction was missing before), and
  adds the column to `query._order_groupby` as the base implementation does. Numbering code
  (create/write/split, mixin) is untouched (AC-3).
- `stock_move_position/tests/test_stock_move_position.py` (AC-4): renamed the sort test to
  `test_order_by_position_is_numeric`; it checks ascending (default and `asc`) order 1..10,
  descending order 10..1, and that `nulls last` is honoured. Existing numbering tests
  (create, add/remove, done transfer, split) are unchanged and pass (AC-3).

Self-test (`/out/selftest.log`, fresh DB `selftest_r2b`, with demo):
`0 failed, 0 error(s) of 8 tests`. `ruff check` and `ruff format --check` pass.
