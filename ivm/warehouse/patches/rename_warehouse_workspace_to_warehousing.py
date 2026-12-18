import frappe


def execute():
	if frappe.db.exists("Workspace", "Warehousing"):
		frappe.db.set_value("Workspace", "Warehousing", "module", "Warehouse")

	if frappe.db.exists("Workspace", "Warehouse"):
		frappe.delete_doc("Workspace", "Warehouse", ignore_permissions=True, force=True)

	frappe.db.set_value(
		"Dock Item", {"link_type": "Sidebar", "link_to": "Warehouse"}, "link_to", "Warehousing"
	)
	if frappe.db.exists("Sidebar", "Warehouse"):
		frappe.delete_doc("Sidebar", "Warehouse", ignore_permissions=True, force=True)

	if frappe.db.get_value("Module Def", "Warehousing", "custom"):
		frappe.delete_doc("Module Def", "Warehousing", ignore_permissions=True, force=True)
