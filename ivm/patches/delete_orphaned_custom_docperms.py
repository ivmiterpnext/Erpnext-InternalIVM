import frappe

ORPHANED_PARENTS = [
	"Calendar Events",
	"Computer Interface Module",
	"Warehouse Employees",
]


def execute():
	"""Delete Custom DocPerm rows left behind after Calendar Events, Computer
	Interface Module, and Warehouse Employees were deleted earlier in this
	cleanup. Deleting a DocType does not cascade-delete its Custom DocPerm
	records -- same pattern as the table/Singles-row orphans already handled
	for other deletions this session.

	Uses frappe.db.delete (direct SQL) rather than frappe.delete_doc: the
	latter silently no-ops here with no error and no traceback, confirmed by
	direct testing. istable=0, so it isn't a conventional child-table block;
	the likely cause is a post-delete permission-cache reload tied to the
	parent doctype, which no longer exists and fails in a way that silently
	rolls back the delete. frappe.db.delete bypasses the document controller
	and its hooks entirely, which is correct here regardless -- there is no
	valid parent document left to mediate through anyway. Idempotent."""

	for parent in ORPHANED_PARENTS:
		frappe.db.delete("Custom DocPerm", {"parent": parent})
