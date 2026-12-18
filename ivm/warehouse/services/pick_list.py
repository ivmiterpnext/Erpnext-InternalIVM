import frappe
from erpnext.stock.doctype.pick_list.pick_list import create_stock_entry as _create_stock_entry
from frappe.model.document import Document
from frappe.utils import flt

from ivm.warehouse.services.inventory import get_available_qty_by_location, get_top_level_warehouse_map


def _get_draft_pick_list(pick_list: str) -> Document:
	pl_doc = frappe.get_doc("Pick List", pick_list)
	if pl_doc.docstatus != 0:
		frappe.throw(f"Pick List {pick_list} is already submitted and cannot be modified")
	return pl_doc


def create_pick_list(company: str) -> str:
	pl_doc = frappe.new_doc("Pick List")
	pl_doc.company = company
	pl_doc.purpose = "Material Transfer"
	pl_doc.pick_manually = 1
	pl_doc.insert(ignore_permissions=True)
	return pl_doc.name


def delete_draft_pick_list(pick_list: str) -> None:
	"""Delete a draft Pick List. Raises if missing or already submitted."""
	docstatus = frappe.db.get_value("Pick List", pick_list, "docstatus")
	if docstatus is None:
		frappe.throw(f"Pick List {pick_list} not found.", frappe.DoesNotExistError)
	if docstatus != 0:
		frappe.throw("Only draft pick lists can be deleted")
	frappe.delete_doc("Pick List", pick_list, ignore_permissions=True)


def _find_location_row_by_name(pl_doc, row_name):
	return next((loc for loc in pl_doc.locations if loc.name == row_name), None)


def _append_location(pl_doc, item_code, warehouse, qty, item_name, uom):
	return pl_doc.append(
		"locations",
		{
			"item_code": item_code,
			"item_name": item_name,
			"warehouse": warehouse,
			"qty": qty,
			"picked_qty": qty,
			"uom": uom,
			"stock_uom": uom,
			"conversion_factor": 1,
		},
	)


@frappe.whitelist()
def remove_pick_list_item(pick_list: str, row_name: str) -> dict:
	pl_doc = _get_draft_pick_list(pick_list)
	if _find_location_row_by_name(pl_doc, row_name) is None:
		frappe.throw(f"Row {row_name} not found in Pick List {pick_list}", exc=frappe.DoesNotExistError)
	pl_doc.locations = [loc for loc in pl_doc.locations if loc.name != row_name]
	pl_doc.save()
	return {"success": True}


@frappe.whitelist()
def update_pick_list_item_qty(pick_list: str, row_name: str, qty: float | str) -> dict:
	qty = flt(qty)
	if qty <= 0:
		frappe.throw("Quantity must be greater than 0")

	pl_doc = _get_draft_pick_list(pick_list)
	loc = _find_location_row_by_name(pl_doc, row_name)
	if loc is None:
		frappe.throw(f"Row {row_name} not found in Pick List {pick_list}", exc=frappe.DoesNotExistError)
	loc.qty = qty
	loc.picked_qty = qty
	pl_doc.save()
	return {"success": True}


@frappe.whitelist()
def set_item_bay_quantities(pick_list: str, item_code: str, bay_quantities: str | dict) -> list[dict]:
	"""qty > 0 adds or updates the bay's row, qty <= 0 removes it; bays not listed are untouched. One save."""
	if isinstance(bay_quantities, str):
		bay_quantities = frappe.parse_json(bay_quantities)

	pl_doc = _get_draft_pick_list(pick_list)
	rows_by_warehouse = {loc.warehouse: loc for loc in pl_doc.locations if loc.item_code == item_code}
	warehouses_to_remove = set()
	item = None

	for warehouse, raw_qty in bay_quantities.items():
		qty = flt(raw_qty)
		row = rows_by_warehouse.get(warehouse)
		if qty <= 0:
			if row:
				warehouses_to_remove.add(warehouse)
		elif row:
			row.qty = row.picked_qty = qty
		else:
			if item is None:
				item = frappe.db.get_value("Item", item_code, ["item_name", "stock_uom"], as_dict=True)
				if not item:
					frappe.throw(f"Item {item_code} not found", frappe.DoesNotExistError)
			_append_location(pl_doc, item_code, warehouse, qty, item.item_name, item.stock_uom)

	pl_doc.locations = [
		loc
		for loc in pl_doc.locations
		if not (loc.item_code == item_code and loc.warehouse in warehouses_to_remove)
	]
	pl_doc.save()

	item_rows = [loc for loc in pl_doc.locations if loc.item_code == item_code]
	available = get_available_qty_by_location([(loc.item_code, loc.warehouse) for loc in item_rows])
	top_level = get_top_level_warehouse_map(list({loc.warehouse for loc in item_rows}))
	return [
		_serialize_location(
			loc,
			available.get((loc.item_code, loc.warehouse), 0),
			top_level.get(loc.warehouse, loc.warehouse),
		)
		for loc in item_rows
	]


def _serialize_location(loc, available_qty: float, top_level_warehouse: str) -> dict:
	return {
		"row_name": loc.name,
		"item_code": loc.item_code,
		"item_name": loc.item_name,
		"warehouse": loc.warehouse,
		"qty": loc.qty,
		"picked_qty": loc.picked_qty,
		"uom": loc.uom,
		"available_qty": available_qty,
		"top_level_warehouse": top_level_warehouse,
	}


def serialize_pick_list(pl_doc: Document) -> dict:
	"""Build a frontend-friendly representation of an existing Pick List."""
	is_draft = pl_doc.docstatus == 0
	available = (
		get_available_qty_by_location([(loc.item_code, loc.warehouse) for loc in pl_doc.locations])
		if is_draft
		else {}
	)
	stock_entry = frappe.db.get_value(
		"Stock Entry", {"pick_list": pl_doc.name, "docstatus": ["!=", 2]}, "name"
	)
	top_level = get_top_level_warehouse_map(list({loc.warehouse for loc in pl_doc.locations}))
	items = [
		_serialize_location(
			loc,
			available.get((loc.item_code, loc.warehouse), 0) if is_draft else loc.stock_qty,
			top_level.get(loc.warehouse, loc.warehouse),
		)
		for loc in pl_doc.locations
	]
	return {
		"pick_list": pl_doc.name,
		"submitted": pl_doc.docstatus == 1,
		"target_warehouse": pl_doc.parent_warehouse,
		"stock_entry": stock_entry,
		"items": items,
	}


def _build_stock_entry_from_pick_list(pl_doc, target_warehouse):
	stock_entry_dict = _create_stock_entry(pl_doc.as_dict())
	if target_warehouse:
		for item in stock_entry_dict.get("items", []):
			if not item.get("t_warehouse"):
				item["t_warehouse"] = target_warehouse
	return frappe.get_doc(stock_entry_dict)


def _link_warehouse_request(stock_entry, pick_list):
	warehouse_request = frappe.db.get_value("Warehouse Request", {"pick_list": pick_list}, "name")
	if warehouse_request:
		stock_entry.custom_warehouse_request = warehouse_request


@frappe.whitelist()
def submit_pick_list(pick_list: str, target_warehouse: str | None = None) -> dict:
	"""Submit the Pick List and create a draft Material Transfer Stock Entry into target_warehouse."""
	pl_doc = _get_draft_pick_list(pick_list)
	if target_warehouse:
		pl_doc.parent_warehouse = target_warehouse
	pl_doc.submit()

	stock_entry = _build_stock_entry_from_pick_list(pl_doc, target_warehouse)
	_link_warehouse_request(stock_entry, pick_list)
	stock_entry.insert()

	return {"pick_list": pl_doc.name, "stock_entry": stock_entry.name}
