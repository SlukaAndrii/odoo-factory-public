# [19.0][FIX] stock_landed_costs_purchase_auto: cancel the landed cost of a cancelled transfer

Module: `stock_landed_costs_purchase_auto` (Odoo 19)

## Request

purchase cancels its moves with stock.move._action_cancel, without going through stock.picking.action_cancel, so a transfer cancelled that way leaves its landed cost in draft for ever. A purchase order whose line quantity keeps being rewritten accumulates one stray draft per rewrite.

_action_cancel hook now cancels a draft landed cost once all its transfers are cancelled.

The second commit makes _create_picking_with_stock_landed_cost return the record it created, so extending modules no longer have to reach for order.landed_cost_ids[-1], which is the order's last landed cost and not necessarily the new one.

## Acceptance criteria

- AC-1: When the transfer of a confirmed purchase order is cancelled by cancelling its moves directly (as purchase does, without the transfer's cancel button), the draft landed cost created for that transfer is cancelled too.
- AC-2: A draft landed cost that also covers a transfer that is not cancelled stays in draft.
- AC-3: The method that creates the transfer and its landed cost on confirmation (`_create_picking_with_stock_landed_cost`) returns the landed cost it created.
- AC-4: The existing behaviour stays: a landed cost is still created on confirmation, also for a basic purchase user and for an order with several transfers.
- AC-5: The module has its own tests for the new behaviour under `stock_landed_costs_purchase_auto/tests`.

<!-- source: https://github.com/OCA/stock-logistics-workflow/pull/2554 (not visible to the agent: specs are copied, store is never mounted) -->
