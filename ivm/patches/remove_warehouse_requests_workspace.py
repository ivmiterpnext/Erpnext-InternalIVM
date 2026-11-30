import frappe

# "Warehouse Requests" standalone workspace is obsolete, superseded by "Warehousing"
# (which already contains the Warehouse Requests section in its own sidebar).
# Its Workspace/Sidebar/Module Def records are ivm-created and no longer
# tracked by fixtures, so fixture sync cannot remove them. Delete explicitly.
# Each delete is guarded by frappe.db.exists, so repeat runs are a no-op.
# Note: IT's own "Warehouse Requests" Section Break sidebar group (parent='IT') is
# intentionally NOT touched.


def execute():
	"""Delete the obsolete Warehouse Requests Workspace, Sidebar, Desktop Icon, and Module Def (idempotent)."""
	if frappe.db.exists("Workspace", "Warehouse Requests"):
		frappe.delete_doc("Workspace", "Warehouse Requests", ignore_permissions=True, force=True)

	if frappe.db.exists("Sidebar", "Warehouse Requests"):
		frappe.delete_doc("Sidebar", "Warehouse Requests", ignore_permissions=True, force=True)

	if frappe.db.exists("Desktop Icon", "Warehouse Requests"):
		frappe.delete_doc("Desktop Icon", "Warehouse Requests", ignore_permissions=True, force=True)

	if frappe.db.exists("Module Def", "Warehouse Requests"):
		frappe.delete_doc("Module Def", "Warehouse Requests", ignore_permissions=True, force=True)
