# Changelog — stock_picking_return_lot

## wizards/stock_return_picking.py
- `_compute_moves_locations` no longer calls `line.copy()` to split a return line per lot.
  `copy()` cannot work while the wizard is computed in an onchange (lines are new records),
  which broke opening the wizard in the form. Lines are now rebuilt with
  `Command.clear()` + `Command.create(...)`, one per lot with a returnable quantity (AC-1).
- Lots whose returnable quantity is 0 (already fully returned) are no longer offered. If no
  lot of a move has anything left, one line with quantity 0 is kept, as the core wizard does
  for fully returned moves (AC-2). Before, whether a returned lot showed up with quantity 0
  depended on the order of the lots.
- New helper `_get_return_line_copy_vals(line)` reads the stored field values of a line,
  including values set by other modules in `super()`, so each line can be duplicated
  without writing to the database (AC-1, AC-3).

## tests/test_stock_picking_return_lot.py
- `setUpClass`: gives the test user `stock.group_production_lot` so the lot column is in
  the wizard view in Form tests, with or without demo data.
- `test_full_return_after_partial_return`: now expects that the fully returned lot_1 is
  not offered (1 line, lot_2 with qty 1) instead of a lot_1 line with qty 0. AC-2 asks for
  this change. The rest of the test (the returned moves) is the same (AC-2, AC-3).
- New `test_return_wizard_form`: opens the wizard through `Form` with the stock picking
  context, as a user does. It checks that there is one line per lot with the right
  quantities, that no line record is written during the onchange, and that the return
  works after saving (AC-1, AC-4).
- New `test_return_wizard_form_after_full_lot_return`: validates a return of lot_1
  (full) and of 1 unit of lot_2, then opens the wizard again through `Form`. Only lot_2 is
  offered, with quantity 1 (AC-2, AC-4).
- The existing tests for the quantity limit, a wrong lot, partial returns and several
  moves with the same or different lots are unchanged and pass (AC-3).

## Testing
- `/out/selftest.log`: fresh DB `selftest_4`, `--with-demo`, tags
  `/stock_picking_return_lot,/stock_picking_return_restricted_qty`, result
  `0 failed, 0 error(s) of 12 tests`.
- `/out/selftest_nodemo.log`: the same run without demo data, also `0 failed, 0 error(s) of 12 tests`.
- Before the fix (wizard code reverted, new tests in place), the run failed:
  `1 failed, 2 error(s) of 8 tests`.
