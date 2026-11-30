import frappe

# "Warehouse Management" workspace is obsolete, superseded by "Warehousing".
# Its Workspace/Sidebar/Module Def records are ivm-created and no longer
# tracked by fixtures, so fixture sync cannot remove them. Delete explicitly.
# Each delete is guarded by frappe.db.exists, so repeat runs are a no-op.


def execute():
	"""Delete the obsolete Warehouse Management Workspace, Sidebar, and Module Def (idempotent)."""
	if frappe.db.exists("Workspace", "Warehouse Management"):
		frappe.delete_doc("Workspace", "Warehouse Management", ignore_permissions=True, force=True)

	if frappe.db.exists("Sidebar", "Warehouse Management"):
		frappe.delete_doc("Sidebar", "Warehouse Management", ignore_permissions=True, force=True)

	if frappe.db.exists("Module Def", "Warehouse Management"):
		frappe.delete_doc("Module Def", "Warehouse Management", ignore_permissions=True, force=True)
