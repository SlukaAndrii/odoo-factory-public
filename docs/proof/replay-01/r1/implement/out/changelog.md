# Changelog

## stock_landed_costs_purchase_auto/models/stock_move.py (new)
- Overrides `stock.move._action_cancel`: after the moves are cancelled, it looks for draft
  landed costs linked to the moves' transfers and cancels those whose transfers are all cancelled.
  This covers cancelling moves directly, as purchase does, and also the transfer's cancel button,
  which calls `_action_cancel` itself. (AC-1, AC-2)
- **Approved policy exception (`sudo_or_sql`) used here:** `self.env["stock.landed.cost"].sudo()`
  to search the landed costs and cancel them, because purchase users cancel the moves but only
  stock managers can read or write landed costs. That is the reason the exception was approved for.
  There is no `sudo()` anywhere else in the change, and no raw SQL.

## stock_landed_costs_purchase_auto/models/__init__.py
- Imports `stock_move`.

## stock_landed_costs_purchase_auto/models/purchase_order.py
- `_create_picking_with_stock_landed_cost` now returns the landed cost it created. (AC-3)

## stock_landed_costs_purchase_auto/tests/test_cancel.py (new), tests/__init__.py
- `test_cancel_moves_cancels_landed_cost`: moves cancelled directly → landed cost cancelled (AC-1)
- `test_cancel_moves_basic_user`: the same as a basic purchase/stock user (AC-1, AC-4)
- `test_cancel_order_cancels_landed_cost`: cancelling the purchase order → landed cost cancelled (AC-1)
- `test_landed_cost_with_other_active_picking_stays_draft`: a landed cost that also covers a
  transfer that is not cancelled stays in draft (AC-2)
- `test_multi_picking_cancel_backorder`: with several transfers, only the cancelled backorder's
  landed cost is cancelled (AC-2, AC-4)
- `test_create_returns_landed_cost`: checks the return value (AC-3)
- The existing tests are unchanged and still pass (AC-4). (AC-5 for all of these)

## Self-test
`/out/selftest.log`: fresh database `selftest_1`, `-i stock_landed_costs_purchase_auto --test-enable`
→ `0 failed, 0 error(s) of 9 tests`.
