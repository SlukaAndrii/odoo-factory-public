# Changelog

## stock_landed_costs_purchase_auto/models/stock_move.py (AC-1, AC-2)
- New `stock.move._action_cancel` override: after the moves are cancelled, it searches the draft landed costs of the affected transfers and cancels those whose transfers are all cancelled. A landed cost that still covers a transfer that is not cancelled stays in draft.
- Uses the approved `sudo_or_sql` exception (this file only): `sudo()` on the `stock.landed.cost` search, because purchase users cancel the moves but only stock managers may read or write landed costs.

## stock_landed_costs_purchase_auto/models/__init__.py
- Imports the new `stock_move` module.

## stock_landed_costs_purchase_auto/models/purchase_order.py (AC-3)
- `_create_picking_with_stock_landed_cost` returns the landed cost it created. The `sudo()` calls in this method were already there; no new ones.

## stock_landed_costs_purchase_auto/tests/test_cancel.py (AC-1..AC-5), tests/__init__.py
- New tests: moves cancelled directly cancel the landed cost (as admin and as a basic purchase user), order cancellation, a landed cost that also covers an active transfer stays draft, a backorder's landed cost is cancelled while the first one stays draft, and the create method returns the new landed cost.
- Round 2 (review feedback): `test_cancel_moves_basic_user` no longer uses `sudo()`. It reads the landed cost through `self.order`, which keeps the admin environment. `tests/` has no `sudo()` left.
- The existing tests in `test_purchase_order.py` are unchanged and still pass (AC-4).

## Self-test
- Fresh database `selftest_r2_1`, `--test-tags /stock_landed_costs_purchase_auto`: `0 failed, 0 error(s) of 9 tests` (see /out/selftest.log).
