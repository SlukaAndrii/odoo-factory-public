# Changelog: stock_restrict_lot fix for _compute_quantities_dict()

## stock_restrict_lot/models/product_product.py
- Removed the `_compute_quantities_dict()` override (AC-4). It put `lot_id` in the context and passed `lot_id=None` to `super()`. That also removed the core `lot_id` filter on quants, so `qty_available` in a lot context counted every lot (the AC-1 bug).
- Kept `_get_domain_locations()`. It still adds `restrict_lot_id = lot_id` to the incoming and outgoing move domains when a `lot_id` is in the context (AC-2). Core v19 now also adds its own `move_line_ids.lot_id` filter on moves.

## stock_restrict_lot/tests/test_restrict_lot.py
- New test `test_compute_quantities_qty_available_per_lot` (AC-1): with 5 units in lot A and 3 in lot B, `qty_available` is 5 for A, 3 for B and 8 with no lot. Run against the old override, this test fails with `8.0 != 5`.
- Changed `test_compute_quantites` (AC-2): the test now puts one unit of each lot in stock and reserves both moves (`_action_assign`) before it checks. It also asserts that each move's line has the expected lot. Core v19 counts a move in a lot context only if its move lines carry that lot, so the old test passed only because of the removed override. All original assertions are kept (outgoing is 2 with no lot, 1 for each lot).
- The other tests are unchanged and all pass (AC-3).

## Self-test
`/out/selftest.log`: fresh database `selftest_1`, `-i stock_restrict_lot --test-enable --test-tags /stock_restrict_lot`, result `0 failed, 0 error(s) of 11 tests`.
