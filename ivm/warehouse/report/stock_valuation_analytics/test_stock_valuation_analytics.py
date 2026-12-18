import frappe
from erpnext.stock.doctype.item.test_item import make_item
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.doctype.stock_reconciliation.test_stock_reconciliation import (
	create_stock_reconciliation,
)
from erpnext.tests.utils import ERPNextTestSuite
from frappe.utils import add_days, add_months, get_first_day, get_last_day, today

from ivm.warehouse.report.stock_valuation_analytics.stock_valuation_analytics import execute

COMPANY = "_Test Company"
WAREHOUSE = "_Test Warehouse - _TC"


def _period_values(columns, row, suffix):
	return [row[column["fieldname"]] for column in columns if column["fieldname"].endswith(suffix)]


class TestStockValuationAnalytics(ERPNextTestSuite):
	def setUp(self):
		self.item = make_item().name
		self.opening_month = get_first_day(add_months(today(), -4))
		self.range_start = add_months(self.opening_month, 2)
		self.range_end = get_last_day(add_months(self.opening_month, 3))

	def run_report(self, **extra_filters):
		filters = frappe._dict(
			company=COMPANY,
			item_code=self.item,
			range="Monthly",
			from_date=self.range_start,
			to_date=self.range_end,
			**extra_filters,
		)
		return execute(filters)

	def receive(self, qty, rate, posting_date):
		make_stock_entry(
			item_code=self.item,
			qty=qty,
			rate=rate,
			to_warehouse=WAREHOUSE,
			company=COMPANY,
			posting_date=posting_date,
		)

	def test_opening_balance_carries_into_periods_without_movement(self):
		self.receive(qty=10, rate=100, posting_date=add_days(self.opening_month, 5))

		columns, data = self.run_report()

		self.assertEqual(len(data), 1)
		self.assertEqual(_period_values(columns, data[0], "_qty"), [10, 10])
		self.assertEqual(_period_values(columns, data[0], "_total"), [1000, 1000])
		self.assertEqual(_period_values(columns, data[0], "_price"), [100, 100])

	def test_stock_reconciliation_resets_balance(self):
		self.receive(qty=10, rate=100, posting_date=add_days(self.range_start, 5))
		create_stock_reconciliation(
			item_code=self.item,
			warehouse=WAREHOUSE,
			company=COMPANY,
			qty=4,
			rate=50,
			posting_date=add_days(add_months(self.range_start, 1), 5),
		)

		columns, data = self.run_report()

		self.assertEqual(_period_values(columns, data[0], "_qty"), [10, 4])
		self.assertEqual(_period_values(columns, data[0], "_total"), [1000, 200])

	def test_hide_zero_qty_items_drops_items_without_stock(self):
		self.receive(qty=5, rate=100, posting_date=add_days(self.opening_month, 5))
		make_stock_entry(
			item_code=self.item,
			qty=5,
			from_warehouse=WAREHOUSE,
			company=COMPANY,
			posting_date=add_days(self.opening_month, 6),
		)

		_columns, visible = self.run_report()
		_columns, hidden = self.run_report(hide_zero_qty_items=1)

		self.assertEqual(len(visible), 1)
		self.assertEqual(hidden, [])
