import frappe

# Legacy icon-grid navigation (Desktop Icon / Workspace Sidebar) is retiring in
# Frappe core (see frappe/desk/RETIRING.md). ivm has migrated to Sidebar/Workspace
# and no longer tracks these records as fixtures. These are the ivm-owned names
# that were previously tracked in hooks.py. Core/ERPNext rows (standard=1) and
# any other non-ivm rows are never listed here.
IVM_DESKTOP_ICONS = [
	"Warehouse Requests",
	"Vending Management",
	"IT",
	"Warehousing",
	"Deployments",
]

IVM_WORKSPACE_SIDEBARS = [
	"Clients",
	"Deployments",
	"Vending Management",
	"Warehouse Management",
	"Warehouse Requests",
	"Warehousing",
]


def _delete_if_ivm_owned(doctype, name):
	"""Delete only if the record exists and is non-standard (ivm-created)."""
	if not frappe.db.exists(doctype, name):
		return
	if frappe.db.get_value(doctype, name, "standard"):
		return
	frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)


def execute():
	"""Delete ivm-owned Desktop Icon and Workspace Sidebar records (idempotent)."""
	for name in IVM_DESKTOP_ICONS:
		_delete_if_ivm_owned("Desktop Icon", name)

	for name in IVM_WORKSPACE_SIDEBARS:
		_delete_if_ivm_owned("Workspace Sidebar", name)
