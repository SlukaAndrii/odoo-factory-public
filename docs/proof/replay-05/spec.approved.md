# [19.0][FIX] stock_picking_return_lot: avoid copying return lines in onchange

Module: `stock_picking_return_lot` (Odoo 19)

## Request

FWP from 18.0: https://github.com/OCA/stock-logistics-workflow/pull/2494

Please @carlos-lopez-tecnativa and @pedrobaeza can you review it?

@Tecnativa

## Acceptance criteria

> Tier B: the PR text is not a usable specification. Write criteria only from what a
> requester would know, without hints at the solution, or keep them missing on purpose
> to test that the factory hands back.

- AC-1: Opening the return wizard of a done transfer with lot-tracked products in the form (as a user does) raises no error and shows one line per lot that can be returned.
- AC-2: After a lot has been fully returned, a new return of the same transfer no longer offers that lot; the remaining lot is offered with its remaining quantity.
- AC-3: The existing return behaviour stays: the quantity limit, the error for a wrong lot, partial returns and several moves of the same product with the same or different lots.
- AC-4: The module has its own tests for these cases under `stock_picking_return_lot/tests`.

<!-- source: https://github.com/OCA/stock-logistics-workflow/pull/2502 (not visible to the agent: specs are copied, store is never mounted) -->
