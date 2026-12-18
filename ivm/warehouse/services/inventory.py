import frappe

# Mirrors ROOT_WAREHOUSE in item_picker_dialog.js; keep in sync.
ROOT_WAREHOUSE = "All Warehouses - I"

_ENABLED_LEAVES_IN_SCOPE = """
	INNER JOIN `tabWarehouse` w ON w.name = b.warehouse
		AND w.lft >= %(lft)s AND w.rgt <= %(rgt)s
		AND w.is_group = 0 AND w.disabled = 0
"""


def get_available_qty_by_location(locations: list[tuple[str, str]]) -> dict[tuple[str, str], float]:
	"""Missing pairs are absent; callers default to 0."""
	if not locations:
		return {}
	item_codes = list({item_code for item_code, _ in locations})
	warehouses = list({warehouse for _, warehouse in locations})
	bins = frappe.get_all(
		"Bin",
		filters={"item_code": ["in", item_codes], "warehouse": ["in", warehouses]},
		fields=["item_code", "warehouse", "actual_qty"],
	)
	return {(b.item_code, b.warehouse): b.actual_qty for b in bins}


def _scope_bounds(parent_warehouse: str | None) -> dict | None:
	return frappe.db.get_value("Warehouse", parent_warehouse or ROOT_WAREHOUSE, ["lft", "rgt"], as_dict=True)


def get_top_level_warehouse_map(warehouse_names: list[str]) -> dict[str, str]:
	if not warehouse_names:
		return {}

	rows = frappe.db.sql(
		"""
		SELECT leaf.name AS leaf_name, ancestor.name AS top_level
		FROM `tabWarehouse` leaf
		JOIN `tabWarehouse` ancestor
			ON leaf.lft >= ancestor.lft AND leaf.rgt <= ancestor.rgt
		JOIN `tabWarehouse` root
			ON ancestor.parent_warehouse = root.name
		WHERE leaf.name IN %(names)s
			AND (root.parent_warehouse IS NULL OR root.parent_warehouse = '')
		""",
		{"names": warehouse_names},
		as_dict=True,
	)

	return {r.leaf_name: r.top_level for r in rows}


@frappe.whitelist()
def get_item_with_warehouse(item_code: str, parent_warehouse: str | None = None) -> dict:
	"""Get item details and all leaf warehouses with stock under parent_warehouse, ordered by qty."""
	item = frappe.db.get_value("Item", item_code, ["item_code", "item_name", "stock_uom"], as_dict=True)
	if not item:
		frappe.throw(f"Item {item_code} not found", frappe.DoesNotExistError)

	bounds = _scope_bounds(parent_warehouse)
	if not bounds:
		return {**item, "warehouses": []}

	warehouses_with_stock = frappe.db.sql(
		f"""
		SELECT b.warehouse, b.actual_qty AS available_qty
		FROM `tabBin` b
		{_ENABLED_LEAVES_IN_SCOPE}
		WHERE b.item_code = %(item_code)s AND b.actual_qty > 0
		ORDER BY b.actual_qty DESC
		""",
		{"item_code": item_code, **bounds},
		as_dict=True,
	)

	if warehouses_with_stock:
		top_level_map = get_top_level_warehouse_map([w["warehouse"] for w in warehouses_with_stock])
		for w in warehouses_with_stock:
			w["top_level_warehouse"] = top_level_map.get(w["warehouse"], w["warehouse"])

	return {**item, "warehouses": warehouses_with_stock}


@frappe.whitelist()
def search_items_in_stock(
	item_name: str | None = None,
	item_code: str | None = None,
	parent_warehouse: str | None = None,
	limit: int = 20,
) -> list[dict]:
	"""Items with stock under parent_warehouse matching every given partial filter (2+ chars), ordered by total qty."""
	filters = {"item_name": (item_name or "").strip(), "item_code": (item_code or "").strip()}
	active_filters = {column: value for column, value in filters.items() if len(value) >= 2}
	if not active_filters:
		return []
	bounds = _scope_bounds(parent_warehouse)
	if not bounds:
		return []

	filter_conditions = "".join(f" AND i.{column} LIKE %({column})s" for column in active_filters)
	return frappe.db.sql(
		f"""
		SELECT b.item_code, i.item_name, i.stock_uom, SUM(b.actual_qty) AS total_qty
		FROM `tabBin` b
		{_ENABLED_LEAVES_IN_SCOPE}
		INNER JOIN `tabItem` i ON i.item_code = b.item_code
		WHERE b.actual_qty > 0
			AND i.disabled = 0{filter_conditions}
		GROUP BY b.item_code
		ORDER BY total_qty DESC
		LIMIT %(limit)s
		""",
		{
			"limit": min(int(limit), 100),
			**bounds,
			**{column: f"%{value}%" for column, value in active_filters.items()},
		},
		as_dict=True,
	)
