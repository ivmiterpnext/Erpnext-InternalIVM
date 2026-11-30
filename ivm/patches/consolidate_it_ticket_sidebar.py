import frappe

# Orphan Workspace / Sidebar / Module Def records that fixture sync cannot
# delete (fixture sync only creates/updates records present in the JSON).
ORPHAN_WORKSPACES = [
	"Permission Change",
	"Onboarding",
	"Receivable",
	"Offboarding",
	"Reconfiguration",
	"Change Request",
	"Desktop Support",
	"Support Queue",
]


def execute():
	"""Delete orphan IT workspaces, sidebars, and module defs (idempotent)."""
	for name in ORPHAN_WORKSPACES:
		if frappe.db.exists("Workspace", name):
			frappe.delete_doc("Workspace", name, ignore_permissions=True, force=True)

	for name in ORPHAN_WORKSPACES:
		if frappe.db.exists("Sidebar", name):
			frappe.delete_doc("Sidebar", name, ignore_permissions=True, force=True)

	for name in ORPHAN_WORKSPACES:
		if frappe.db.exists("Module Def", name):
			frappe.delete_doc("Module Def", name, ignore_permissions=True, force=True)

	for name in ORPHAN_WORKSPACES:
		if frappe.db.exists("Workspace Sidebar", name):
			frappe.delete_doc("Workspace Sidebar", name, ignore_permissions=True, force=True)

	for name in ORPHAN_WORKSPACES:
		if frappe.db.exists("Desktop Icon", name):
			frappe.delete_doc("Desktop Icon", name, ignore_permissions=True, force=True)
