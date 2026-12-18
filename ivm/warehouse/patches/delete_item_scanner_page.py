import frappe


def execute():
	if frappe.db.exists("Page", "item_scanner"):
		frappe.delete_doc("Page", "item_scanner", ignore_permissions=True, force=True)
