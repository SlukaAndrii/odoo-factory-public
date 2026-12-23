# stock_move_position: sort the moves by position as numbers

## stock_move_position/models/stock_move.py
- `_order_field_to_sql()` override (AC-1, AC-2): when moves are ordered by `position`
  in SQL (search, list views, `order=` arguments), the order first uses the
  position cast to a number (only for all-digit values, `CASE WHEN position ~ '^[0-9]+$'`),
  then the original text order. "10" now comes after "9" in ascending order and first in
  descending order. Values that are not numbers come after the numbered ones in ascending
  order (before them in descending order), sorted as text. This is an ORDER BY
  expression built with `odoo.tools.SQL`; there is no `cr.execute`.
- `_sorted_order_to_function()` override + `_position_sort_key()` helper (AC-1, AC-2): gives
  `recordset.sorted("position [asc|desc]")` the same numeric order in Python. Other
  order parts still go to the standard implementation.
- Numbering (create, write, split, mixin renumbering) is unchanged (AC-3).

## stock_move_position/tests/test_stock_move_position.py (AC-4, AC-3)
- `test_search_order_position_numeric`: a transfer with positions 1..10; `search()` with
  `order="position"` and `order="position desc"`.
- `test_sorted_position_numeric`: the same with `sorted("position")`, `sorted("position desc")`
  and `reverse=True`.
- `test_order_position_not_numeric`: a mix of numeric and non-numeric positions.
- `test_remove_move_renumbers`: removing a move renumbers the others (AC-3). The existing
  tests for numbering on create, add, done transfer and split are unchanged and still pass.

## Self-test
New database `selftest_2`, with stock_move_position installed (addons path includes
/deps/server-ux): `0 failed, 0 error(s) of 11 tests` (see /out/selftest.log).
