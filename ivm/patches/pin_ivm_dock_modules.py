import frappe

MODULE_DOCK_ENTRIES = [
	{"module": "Deployments", "title": "Deployments", "icon": "clipboard-list"},
	{"module": "IT", "title": "IT", "icon": "monitor"},
	{"module": "Warehousing", "title": "Warehouse", "icon": "warehouse"},
	{"module": "Vending Management", "title": "Vending Management", "icon": "shopping-cart"},
]


def execute():
	"""Pin IT, Warehousing, and Vending Management onto ivm's own dock, alongside the
	Deployments pin added by consolidate_deployments_navigation. Gives the ivm app's
	landing rail one icon per core module instead of just Deployments.

	Idempotent -- skips any module already pinned, and skips any module whose Sidebar
	doesn't exist on this site rather than failing."""

	dock_name = frappe.db.get_value("Dock", {"app": "ivm", "user": "", "standard": 0}, "name")
	if not dock_name:
		dock_name = (
			frappe.get_doc({"doctype": "Dock", "app": "ivm", "user": "", "standard": 0})
			.insert(ignore_permissions=True)
			.name
		)

	existing_links = set(
		frappe.get_all(
			"Dock Item",
			filters={"parent": dock_name, "parenttype": "Dock", "link_type": "Sidebar"},
			pluck="link_to",
		)
	)

	dock = frappe.get_doc("Dock", dock_name)
	changed = False
	for entry in MODULE_DOCK_ENTRIES:
		if entry["module"] in existing_links:
			continue
		if not frappe.db.exists("Sidebar", entry["module"]):
			continue
		dock.append(
			"items",
			{
				"link_type": "Sidebar",
				"link_to": entry["module"],
				"title": entry["title"],
				"icon": entry["icon"],
				"added": 1,
				"hidden": 0,
			},
		)
		changed = True

	if changed:
		dock.save(ignore_permissions=True)
