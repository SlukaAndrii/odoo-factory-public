# Hidden test written for the factory (not part of OCA PR 2561).
# The first version used the numbers of the spec's own example (5 / 3 / 8); the agent wrote its
# own test on them, so they no longer prove anything independently. These cases are new.
from odoo.addons.base.tests.common import BaseCommon


class TestHoldoutLotQuantities(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env.ref("stock.warehouse0")
        cls.stock_loc = cls.warehouse.lot_stock_id
        cls.shelf = cls.env["stock.location"].create(
            {"name": "Shelf H", "usage": "internal", "location_id": cls.stock_loc.id}
        )
        cls.product = cls.env["product.product"].create(
            {"name": "Lot product H", "type": "consu", "is_storable": True, "tracking": "lot"}
        )
        company = cls.warehouse.company_id.id
        cls.lot_a, cls.lot_b, cls.lot_c = cls.env["stock.lot"].create(
            [{"name": n, "product_id": cls.product.id, "company_id": company}
             for n in ("H-A", "H-B", "H-C")]
        )
        for lot, loc, qty in ((cls.lot_a, cls.stock_loc, 4), (cls.lot_a, cls.shelf, 3),
                              (cls.lot_b, cls.stock_loc, 2)):
            cls.env["stock.quant"].create(
                {"product_id": cls.product.id, "location_id": loc.id,
                 "lot_id": lot.id, "inventory_quantity": qty}
            ).action_apply_inventory()

    def _on_hand(self, lot=None):
        product = self.product.with_context(lot_id=lot.id) if lot else self.product
        product.invalidate_recordset()
        return product.qty_available

    # @ac AC-1
    def test_on_hand_of_one_lot_across_locations(self):
        self.assertEqual(self._on_hand(self.lot_a), 7)
        self.assertEqual(self._on_hand(self.lot_b), 2)

    # @ac AC-1
    def test_on_hand_of_a_lot_without_stock(self):
        self.assertEqual(self._on_hand(self.lot_c), 0)

    # @ac AC-1
    def test_on_hand_without_a_lot(self):
        self.assertEqual(self._on_hand(), 9)
