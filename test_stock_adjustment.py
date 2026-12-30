import unittest
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models import ItemCategory, StockItem, StockTransaction, TransactionType
from app.routers.inventory import adjust_stock, StockAdjustment
from app.schemas.inventory import CutSteelRequest
from app.services.inventory_service import cut_steel_generate_wip


@compiles(JSONB, "sqlite")
def sqlite_json(element, compiler, **kw):
    return "JSON"


class StockTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        for model in (ItemCategory, StockItem, StockTransaction):
            model.__table__.create(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.item = StockItem(item_type="RAW_MATERIAL", quantity=1000,
                              category=ItemCategory(name="Çelik", is_cuttable=True, base_uom="kg"),
                              attributes={"initial_length_mm": 2000, "alloy": "A"})
        self.db.add(self.item)
        self.db.commit()

    def cut(self, length=200, kg=100, kerf=2.5):
        return cut_steel_generate_wip(self.db, CutSteelRequest(
            parent_stock_item_id=self.item.id, cut_quantity=kg, kerf_mm=kerf,
            child_attributes={"length_mm": length}))

    def adjust(self, qty, length, expected=1000):
        return adjust_stock(self.item.id, StockAdjustment(
            expected_quantity=expected, expected_length_mm=2000,
            quantity=qty, length_mm=length, reason="Sayım", verify_length=True),
            self.db, SimpleNamespace(id=5, username="test"))

    def test_cut(self):
        result = self.cut()
        self.assertEqual(result.parent.quantity, 900)
        self.assertEqual(result.parent.attributes["length_mm"], 1797.5)
        self.assertEqual(result.child.attributes["length_mm"], 200)
        self.assertEqual(result.transactions[0].meta_data["kerf_mm"], 2.5)
        self.assertEqual(self.cut().parent.attributes["length_mm"], 1595)
        self.assertEqual(self.item.attributes["initial_length_mm"], 2000)

    def test_reject(self):
        for args in [(1999, 900), (200, 1000), (0, 5), (200, 1001)]:
            with self.assertRaises(HTTPException):
                self.cut(*args)
        self.assertEqual(self.db.query(StockTransaction).count(), 0)
        self.assertEqual(self.item.quantity, 1000)

    def test_adjust(self):
        tx = self.adjust(1001.5, 1999)
        self.assertEqual(float(tx.quantity_change), 1.5)
        self.assertEqual(tx.meta_data["username"], "test")
        self.assertEqual(self.item.attributes["alloy"], "A")
        with self.assertRaises(HTTPException) as conflict:
            self.adjust(998, 2000)
        self.assertEqual(conflict.exception.status_code, 409)

    def test_old_cut(self):
        self.db.add(StockTransaction(stock_item_id=self.item.id, transaction_type=TransactionType.PARTIAL_CONSUME,
                                     quantity_change=-5, quantity_after=1000))
        self.db.commit()
        with self.assertRaises(HTTPException):
            self.cut()
        self.adjust(1000, 2000)
        self.cut()

    def test_full_cut(self):
        self.assertFalse(self.cut(1998, 1000, 2).parent.is_active)

    def test_rollback_with_operation(self):
        cut_steel_generate_wip(self.db, CutSteelRequest(
            parent_stock_item_id=self.item.id, cut_quantity=100,
            child_attributes={"length_mm": 200}), commit=False)
        self.db.rollback()
        self.assertEqual(self.db.query(StockTransaction).count(), 0)
        self.assertEqual(self.item.quantity, 1000)

    def test_missing_length(self):
        self.item.attributes = {}
        self.db.commit()
        with self.assertRaises(HTTPException):
            self.cut()

    def test_length_only(self):
        tx = self.adjust(1000, 1992.5)
        self.assertEqual(tx.quantity_change, 0)
        self.assertEqual(tx.meta_data["length_after_mm"], 1992.5)

    def test_lot_items_include_current_die_assignment(self):
        from datetime import datetime
        from app.models import Die, DieComponent, ComponentType, DieType, Lot, Location, MaterialProfile, Supplier, File
        from app.routers.inventory import list_stock_items

        for model in (Die, DieComponent, ComponentType, DieType, Lot, Location, MaterialProfile, Supplier, File):
            model.__table__.create(self.db.get_bind())
        lot = Lot(lot_number="L1", receive_date=datetime.now())
        self.item.lot = lot
        wip = StockItem(item_type="WIP", quantity=10, category=self.item.category, lot=lot)
        die = Die(die_number="D42", die_diameter_mm=100, total_package_length_mm=50,
                  die_type_id=1, profile_no="P", figure_count=1, customer_name="Test", press_code="A")
        self.db.add(DieComponent(stock_item=wip, die=die, package_length_mm=50,
                                 theoretical_consumption_kg=10, component_type=ComponentType(code="M", name="Matris")))
        self.db.commit()
        rows = {row.id: row for row in list_stock_items(lot_id=lot.id, db=self.db)}
        self.assertEqual(rows[self.item.id].die_assignments, [])
        assignment, = rows[wip.id].die_assignments
        self.assertEqual((assignment.die_number, assignment.component), ("D42", "Matris"))

    def test_negative(self):
        with self.assertRaises(HTTPException):
            self.adjust(-1, 100)
