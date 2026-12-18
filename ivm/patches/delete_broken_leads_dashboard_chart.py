import frappe


def execute():
	"""Delete 'All Leads Last 30 Days Old', a dashboard chart that references a
	report ('All Leads Last 30 Days') which does not exist anywhere in the
	system -- already non-functional. Confirmed by the user to delete rather
	than investigate further. Idempotent."""

	if frappe.db.exists("Dashboard Chart", "All Leads Last 30 Days Old"):
		frappe.delete_doc(
			"Dashboard Chart", "All Leads Last 30 Days Old", ignore_permissions=True, force=True
		)
