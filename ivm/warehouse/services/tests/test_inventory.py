"""Integration tests for ivm.warehouse.services.inventory"""

import frappe
from erpnext.stock.doctype.item.test_item import make_item
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.tests.utils import ERPNextTestSuite

from ivm.warehouse.services.inventory import (
	get_available_qty_by_location,
	get_item_with_warehouse,
	get_top_level_warehouse_map,
	search_items_in_stock,
)

COMPANY = "_Test Company"
GROUP_WAREHOUSE = "All Warehouses - _TC"
LEAF_WH_1 = "Stores - _TC"
LEAF_WH_2 = "Finished Goods - _TC"
SMALL_GROUP = "_Test Warehouse Group - _TC"
SMALL_GROUP_C1 = "_Test Warehouse Group-C1 - _TC"
SMALL_GROUP_C2 = "_Test Warehouse Group-C2 - _TC"


def _seed_stock(item_code, warehouse=LEAF_WH_1, qty=100, rate=10):
	"""Create stock via Material Receipt so Bin.actual_qty is populated."""
	make_stock_entry(
		item_code=item_code,
		qty=qty,
		basic_rate=rate,
		to_warehouse=warehouse,
		company=COMPANY,
		stock_entry_type="Material Receipt",
	)


class TestGetAvailableQtyByLocation(ERPNextTestSuite):
	def test_empty_list_returns_empty_dict(self):
		self.assertEqual(get_available_qty_by_location([]), {})

	def test_returns_qty_for_requested_pairs(self):
		item_a = make_item()
		item_b = make_item()
		_seed_stock(item_a.name, warehouse=LEAF_WH_1, qty=30)
		_seed_stock(item_b.name, warehouse=LEAF_WH_2, qty=50)
		result = get_available_qty_by_location([(item_a.name, LEAF_WH_1), (item_b.name, LEAF_WH_2)])
		self.assertEqual(result[(item_a.name, LEAF_WH_1)], 30)
		self.assertEqual(result[(item_b.name, LEAF_WH_2)], 50)

	def test_missing_pair_absent_from_result(self):
		item = make_item()
		result = get_available_qty_by_location([(item.name, LEAF_WH_1)])
		self.assertNotIn((item.name, LEAF_WH_1), result)


class TestGetTopLevelWarehouseMap(ERPNextTestSuite):
	def test_empty_list_returns_empty_dict(self):
		self.assertEqual(get_top_level_warehouse_map([]), {})

	def test_direct_children_of_root_map_to_themselves(self):
		result = get_top_level_warehouse_map(["Stores - _TC", "Finished Goods - _TC"])
		self.assertEqual(result["Stores - _TC"], "Stores - _TC")
		self.assertEqual(result["Finished Goods - _TC"], "Finished Goods - _TC")

	def test_small_group_children_map_to_themselves(self):
		result = get_top_level_warehouse_map([SMALL_GROUP_C1])
		self.assertEqual(result[SMALL_GROUP_C1], SMALL_GROUP_C1)


class TestGetItemWithWarehouse(ERPNextTestSuite):
	def test_nonexistent_item_raises(self):
		with self.assertRaises(frappe.DoesNotExistError):
			get_item_with_warehouse("ITEM-DOES-NOT-EXIST-999", parent_warehouse=GROUP_WAREHOUSE)

	def test_item_with_no_stock_returns_empty_warehouses(self):
		item = make_item()
		result = get_item_with_warehouse(item.name, parent_warehouse=GROUP_WAREHOUSE)
		self.assertEqual(result["item_code"], item.name)
		self.assertTrue(result["item_name"])
		self.assertTrue(result["stock_uom"])
		self.assertEqual(result["warehouses"], [])

	def test_returns_warehouses_sorted_by_qty_desc(self):
		item = make_item()
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=30)
		_seed_stock(item.name, warehouse=LEAF_WH_2, qty=50)
		result = get_item_with_warehouse(item.name, parent_warehouse=GROUP_WAREHOUSE)
		whs = result["warehouses"]
		self.assertEqual(len(whs), 2)
		self.assertEqual(whs[0]["warehouse"], LEAF_WH_2)
		self.assertEqual(whs[0]["available_qty"], 50)
		self.assertEqual(whs[1]["warehouse"], LEAF_WH_1)
		self.assertEqual(whs[1]["available_qty"], 30)

	def test_excludes_zero_stock_warehouses(self):
		item = make_item()
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		result = get_item_with_warehouse(item.name, parent_warehouse=GROUP_WAREHOUSE)
		warehouse_names = [w["warehouse"] for w in result["warehouses"]]
		self.assertIn(LEAF_WH_1, warehouse_names)
		self.assertNotIn(LEAF_WH_2, warehouse_names)

	def test_top_level_warehouse_populated(self):
		item = make_item()
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		result = get_item_with_warehouse(item.name, parent_warehouse=GROUP_WAREHOUSE)
		self.assertEqual(result["warehouses"][0]["top_level_warehouse"], "Stores - _TC")

	def test_leaf_scope_returns_only_that_warehouse(self):
		item = make_item()
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		_seed_stock(item.name, warehouse=LEAF_WH_2, qty=10)
		result = get_item_with_warehouse(item.name, parent_warehouse=LEAF_WH_1)
		warehouse_names = [w["warehouse"] for w in result["warehouses"]]
		self.assertEqual(warehouse_names, [LEAF_WH_1])

	def test_group_scope_excludes_warehouses_outside_subtree(self):
		item = make_item()
		_seed_stock(item.name, warehouse=SMALL_GROUP_C1, qty=10)
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		result = get_item_with_warehouse(item.name, parent_warehouse=SMALL_GROUP)
		warehouse_names = [w["warehouse"] for w in result["warehouses"]]
		self.assertEqual(warehouse_names, [SMALL_GROUP_C1])

	def test_unknown_scope_returns_empty(self):
		item = make_item()
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		result = get_item_with_warehouse(item.name, parent_warehouse="NO-SUCH-WAREHOUSE")
		self.assertEqual(result["warehouses"], [])


class TestSearchItemsInStock(ERPNextTestSuite):
	def _codes(self, results):
		return [row["item_code"] for row in results]

	def test_short_filters_return_empty(self):
		self.assertEqual(
			search_items_in_stock(item_name="A", item_code="B", parent_warehouse=GROUP_WAREHOUSE), []
		)

	def test_no_filters_return_empty(self):
		self.assertEqual(search_items_in_stock(parent_warehouse=GROUP_WAREHOUSE), [])

	def test_finds_item_by_partial_name(self):
		item = make_item(properties={"item_name": "Hydraulic Pump XYZ123"})
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=25)
		results = search_items_in_stock(item_name="Hydraulic", parent_warehouse=GROUP_WAREHOUSE)
		self.assertIn(item.name, self._codes(results))

	def test_finds_item_by_partial_code(self):
		code = f"PICKCODE-{frappe.generate_hash(length=6)}"
		make_item(code)
		_seed_stock(code, warehouse=LEAF_WH_1, qty=5)
		results = search_items_in_stock(item_code=code[:12], parent_warehouse=GROUP_WAREHOUSE)
		self.assertIn(code, self._codes(results))

	def test_combined_filters_must_all_match(self):
		code = f"PICKAND-{frappe.generate_hash(length=6)}"
		make_item(code, properties={"item_name": "Gasket Ring"})
		_seed_stock(code, warehouse=LEAF_WH_1, qty=5)
		matching = search_items_in_stock(item_code=code, item_name="Gasket", parent_warehouse=GROUP_WAREHOUSE)
		self.assertIn(code, self._codes(matching))
		self.assertEqual(
			search_items_in_stock(item_code=code, item_name="ZZZNOMATCH", parent_warehouse=GROUP_WAREHOUSE),
			[],
		)

	def test_no_match_returns_empty(self):
		item = make_item()
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		results = search_items_in_stock(item_name="ZZZNONEXISTENT99", parent_warehouse=GROUP_WAREHOUSE)
		self.assertEqual(results, [])

	def test_limit_restricts_result_count(self):
		items = [make_item(properties={"item_name": f"LimitTestPart {i}"}) for i in range(3)]
		for item in items:
			_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		results = search_items_in_stock(item_name="LimitTestPart", parent_warehouse=GROUP_WAREHOUSE, limit=1)
		self.assertEqual(len(results), 1)

	def test_scope_excludes_stock_outside_subtree(self):
		item = make_item(properties={"item_name": "ScopeProbe Gadget"})
		_seed_stock(item.name, warehouse=LEAF_WH_1, qty=10)
		results = search_items_in_stock(item_name="ScopeProbe", parent_warehouse=SMALL_GROUP)
		self.assertEqual(results, [])
