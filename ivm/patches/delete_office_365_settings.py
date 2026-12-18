import frappe


def execute():
	"""Delete the abandoned 'Office 365 Settings' Single doctype and its data.

	Held real but orphaned Microsoft Graph OAuth credentials (client_id/secret,
	tenant_id, access token) configured in 2024, but its only consumer -- the
	Calendar Events doctype -- was already deleted as abandoned Korecent
	scaffolding (1 test record ever, no real sync logic). Confirmed separately
	this has nothing to do with the site's actual SSO integration (a different,
	unrelated Social Login Key record with its own distinct client_id already
	handles Microsoft login).

	Single doctypes store data in the shared tabSingles table rather than their
	own table, so deleting the DocType record alone does not clean that up --
	explicitly dropped here too. Also explicitly removes the dangling Sidebar
	Item link on the IVM sidebar, since standard-content sync only adds/updates
	and won't remove a row absent from its own source file. Idempotent."""

	if frappe.db.exists("DocType", "Office 365 Settings"):
		frappe.delete_doc("DocType", "Office 365 Settings", ignore_permissions=True, force=True)

	frappe.db.sql("DELETE FROM `tabSingles` WHERE doctype='Office 365 Settings'")
	frappe.db.sql("DELETE FROM `tabSidebar Item` WHERE parent='IVM' AND link_to='Office 365 Settings'")
