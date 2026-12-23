# [19.0][FIX] stock_restrict_lot: Fix _compute_quantities_dict() method

Module: `stock_restrict_lot` (Odoo 19)

## Request

Fix `_compute_quantities_dict()` method

You must **NOT** override the `_compute_quantities_dict()` method, as this would completely alter its behaviour compared to v18; it is important that the tests verify exactly what they are supposed to, and not incorrect behaviour.

Related to https://github.com/OCA/stock-logistics-workflow/pull/2151

Please @carlos-lopez-tecnativa and @pedrobaeza can you review it?

@Tecnativa

## Acceptance criteria

- AC-1: The on-hand quantity of a lot-tracked product read in the context of one lot counts only that lot: with 5 units in lot A and 3 in lot B, it is 5 for A, 3 for B and 8 without a lot.
- AC-2: The outgoing quantity read in the context of one lot still counts only the moves restricted to that lot.
- AC-3: The existing lot restriction behaviour stays: propagation to origin and destination moves, split and copy, reservation, procurement in two steps and the validation errors.
- AC-4: `stock_restrict_lot` no longer overrides `_compute_quantities_dict()`.

<!-- source: https://github.com/OCA/stock-logistics-workflow/pull/2561 (not visible to the agent: specs are copied, store is never mounted) -->
