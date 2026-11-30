import frappe

# "Clients" Workspace is obsolete. Its content (Customer/Contact quick lists plus
# orphaned Workspace Link rows) is superseded by the Customer/CRM navigation.
# Its Workspace/Sidebar/Module Def records are ivm-created and removed from
# fixture tracking, so fixture sync cannot remove them. Delete explicitly.
# Each delete is guarded by frappe.db.exists, so repeat runs are a no-op.
# Child rows (Workspace Link/Quick List, Sidebar Item) cascade with their parents.


def execute():
	"""Delete the obsolete Clients Workspace, Sidebar, and Module Def (idempotent)."""
	if frappe.db.exists("Workspace", "Clients"):
		frappe.delete_doc("Workspace", "Clients", ignore_permissions=True, force=True)

	if frappe.db.exists("Sidebar", "Clients"):
		frappe.delete_doc("Sidebar", "Clients", ignore_permissions=True, force=True)

	if frappe.db.exists("Module Def", "Clients"):
		frappe.delete_doc("Module Def", "Clients", ignore_permissions=True, force=True)
