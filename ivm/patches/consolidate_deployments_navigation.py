import frappe


def execute():
	"""Consolidate the Deployments navigation shell onto the real ivm-owned
	'Deployments' module, and move its pinned landing-page icon from the
	ERPNext dock to the ivm dock.

	A prior change repointed Workspace 'Deployments' from the orphan
	'Deployments (Custom)' module to the real ivm 'Deployments' module. That
	left the working Sidebar shell (Dashboard / All Open Deployments / My
	Open Deployments links) and its pinned dock icon behind on the orphan
	module, leaving the real module with no navigation shell of its own and
	a stray entry under the ERPNext dock.

	Idempotent, and a no-op on any site where the old 'Deployments (Custom)'
	shell was never created (e.g. nobody pinned the icon there)."""

	old_name = "Deployments (Custom)"
	new_name = "Deployments"

	if frappe.db.exists("Sidebar", old_name):
		if frappe.db.exists("Sidebar", new_name):
			# The standard ivm/deployments sidebar is synced before patches run.
			frappe.db.set_value(
				"Dock Item", {"link_type": "Sidebar", "link_to": old_name}, "link_to", new_name
			)
			frappe.delete_doc("Sidebar", old_name, ignore_permissions=True, force=True)
		else:
			sidebar = frappe.get_doc("Sidebar", old_name)
			sidebar.title = new_name
			sidebar.module = new_name
			sidebar.save(ignore_permissions=True)

	dock_item = frappe.db.get_value(
		"Dock Item",
		{"link_type": "Sidebar", "link_to": new_name, "parenttype": "Dock"},
		["name", "parent"],
		as_dict=True,
	)
	if dock_item:
		parent_app = frappe.db.get_value("Dock", dock_item.parent, "app")
		if parent_app != "ivm":
			ivm_dock = frappe.db.get_value("Dock", {"app": "ivm", "user": "", "standard": 0}, "name")
			if ivm_dock:
				frappe.db.set_value("Dock Item", dock_item.name, "parent", ivm_dock)

	if frappe.db.exists("Module Def", old_name):
		if frappe.db.get_value("Module Def", old_name, "custom"):
			still_referenced = (
				frappe.db.exists("Workspace", {"module": old_name})
				or frappe.db.exists("Sidebar", {"module": old_name})
				or frappe.db.exists("DocType", {"module": old_name})
			)
			if not still_referenced:
				frappe.delete_doc("Module Def", old_name, ignore_permissions=True, force=True)
