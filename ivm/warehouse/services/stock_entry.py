import frappe


@frappe.whitelist()
def get_stock_entry_items_from_warehouse_request(warehouse_request: str) -> list[dict]:
	"""Items from submitted Material Transfer Stock Entries for a Warehouse Request, summed by (item_code, target warehouse)."""
	entry_names = frappe.get_all(
		"Stock Entry",
		filters={
			"docstatus": 1,
			"stock_entry_type": "Material Transfer",
			"custom_warehouse_request": warehouse_request,
		},
		pluck="name",
	)
	if not entry_names:
		return []

	rows = frappe.get_all(
		"Stock Entry Detail",
		filters={"parent": ["in", entry_names]},
		fields=["item_code", "t_warehouse", "qty", "uom", "basic_rate"],
	)

	item_codes = list({row.item_code for row in rows})
	item_details = {
		d.name: d
		for d in frappe.get_all(
			"Item",
			filters={"name": ["in", item_codes]},
			fields=["name", "item_name", "description", "stock_uom"],
		)
	}

	items_dict = {}
	for row in rows:
		key = (row.item_code, row.t_warehouse)
		if key in items_dict:
			items_dict[key]["qty"] += row.qty
		else:
			item = item_details[row.item_code]
			items_dict[key] = {
				"item_code": row.item_code,
				"item_name": item.item_name,
				"description": item.description or item.item_name,
				"qty": row.qty,
				"uom": row.uom,
				"stock_uom": item.stock_uom,
				"conversion_factor": 1,
				"warehouse": row.t_warehouse,
				"rate": row.basic_rate or 0,
				"price_list_rate": row.basic_rate or 0,
			}

	return list(items_dict.values())
