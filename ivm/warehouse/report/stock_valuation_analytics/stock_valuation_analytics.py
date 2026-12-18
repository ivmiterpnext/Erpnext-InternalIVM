from bisect import bisect_right
from datetime import date
from typing import NamedTuple

import erpnext
import frappe
from erpnext.stock.report.stock_analytics.stock_analytics import (
	get_item_details,
	get_items,
	get_period,
	get_period_date_ranges,
	get_stock_ledger_entries,
)
from erpnext.stock.utils import is_reposting_item_valuation_in_progress
from frappe import _, scrub
from frappe.utils import getdate

BEFORE_RANGE = -1


class StockTotals(NamedTuple):
	qty: float
	value: float


NO_STOCK = StockTotals(0.0, 0.0)


class Period(NamedTuple):
	start: date
	label: str
	key: str


def execute(filters=None):
	is_reposting_item_valuation_in_progress()
	filters = frappe._dict(filters or {})
	filters.company = filters.get("company") or erpnext.get_default_company()
	periods = get_periods(filters)
	return get_columns(periods), get_data(filters, periods)


def get_periods(filters) -> list[Period]:
	periods = []
	for start_date, end_date in get_period_date_ranges(filters):
		label = get_period(end_date, filters)
		periods.append(Period(start=getdate(start_date), label=label, key=scrub(label)))
	return periods


def get_columns(periods: list[Period]) -> list[dict]:
	columns = [
		{"label": _("Item"), "options": "Item", "fieldname": "name", "fieldtype": "Link", "width": 280},
		{"label": _("Item Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 200},
		{"label": _("UOM"), "fieldname": "uom", "fieldtype": "Data", "width": 120},
	]
	for period in periods:
		columns += [
			{
				"label": _("{0} Qty").format(period.label),
				"fieldname": f"{period.key}_qty",
				"fieldtype": "Float",
				"width": 90,
				"disable_total": 1,
			},
			{
				"label": _("{0} Price").format(period.label),
				"fieldname": f"{period.key}_price",
				"fieldtype": "Currency",
				"width": 100,
				"disable_total": 1,
			},
			{
				"label": _("{0} Total").format(period.label),
				"fieldname": f"{period.key}_total",
				"fieldtype": "Currency",
				"width": 110,
			},
		]
	return columns


def get_data(filters, periods: list[Period]) -> list[dict]:
	items = get_items(filters)
	stock_ledger_entries = get_stock_ledger_entries(filters, items)
	item_details = get_item_details(items, stock_ledger_entries)
	snapshots = get_period_snapshots(stock_ledger_entries, periods)
	today = getdate()

	rows = []
	for item in item_details.values():
		item_snapshots = snapshots.get(item.name, {})
		carried = item_snapshots.get(BEFORE_RANGE, NO_STOCK)
		row = {"name": item.name, "item_name": item.item_name, "uom": item.stock_uom}
		has_qty = False

		for index, period in enumerate(periods):
			carried = item_snapshots.get(index, carried)
			totals = carried if today >= period.start else None
			row.update(get_period_cells(period, totals))
			has_qty = has_qty or bool(totals and totals.qty)

		if filters.get("hide_zero_qty_items") and not has_qty:
			continue
		rows.append(row)

	return rows


def get_period_snapshots(stock_ledger_entries, periods: list[Period]) -> dict[str, dict[int, StockTotals]]:
	"""Item totals as of the last entry in each period index; BEFORE_RANGE holds the opening balance."""
	period_starts = [period.start for period in periods]
	warehouse_balances: dict[tuple[str, str], StockTotals] = {}
	item_totals: dict[str, StockTotals] = {}
	snapshots: dict[str, dict[int, StockTotals]] = {}

	for entry in stock_ledger_entries:
		balance_key = (entry.item_code, entry.warehouse)
		previous = warehouse_balances.get(balance_key, NO_STOCK)
		current = get_balance_after(entry, previous)
		warehouse_balances[balance_key] = current

		item_total = item_totals.get(entry.item_code, NO_STOCK)
		item_total = StockTotals(
			item_total.qty + current.qty - previous.qty,
			item_total.value + current.value - previous.value,
		)
		item_totals[entry.item_code] = item_total

		period_index = bisect_right(period_starts, getdate(entry.posting_date)) - 1
		snapshots.setdefault(entry.item_code, {})[period_index] = item_total

	return snapshots


def get_balance_after(entry, previous: StockTotals) -> StockTotals:
	if entry.voucher_type == "Stock Reconciliation" and not entry.batch_no:
		return StockTotals(entry.qty_after_transaction, entry.stock_value)
	return StockTotals(previous.qty + entry.actual_qty, previous.value + entry.stock_value_difference)


def get_period_cells(period: Period, totals: StockTotals | None) -> dict:
	if totals is None:
		return {f"{period.key}_qty": None, f"{period.key}_price": None, f"{period.key}_total": None}
	return {
		f"{period.key}_qty": totals.qty,
		f"{period.key}_price": totals.value / totals.qty if totals.qty else None,
		f"{period.key}_total": totals.value,
	}
