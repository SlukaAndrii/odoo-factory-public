# [19.0][IMP] stock_move_position: sort the moves by position as numbers

Module: `stock_move_position` (Odoo 19)

## Request

The position is a char field: sorting on it put "10" right after "1".

## Acceptance criteria

- AC-1: Moves sorted by `position` ascending follow the numbers: in a transfer with positions 1 to 10, position 10 comes after 9, not right after 1.
- AC-2: Moves sorted by `position` descending follow the numbers too: position 10 comes first, then 9.
- AC-3: The numbering itself does not change: positions are still set on create, renumbered when moves are added to or removed from a transfer, kept on a done transfer, and kept by a split move.
- AC-4: The module has its own test for the numeric sort under `stock_move_position/tests`.

<!-- source: https://github.com/OCA/stock-logistics-workflow/pull/2580 (not visible to the agent: specs are copied, store is never mounted) -->
