import frappe

BROKEN_CHARTS = [
	"Cases by Type and Reason",
	"Open Cases by Type and Reason",
	"Total Closed Tickets in the Last 7 Days",
]


def execute():
	"""Delete 3 broken dashboard charts found while sorting IT-module content.

	'Cases by Type and Reason' and 'Open Cases by Type and Reason' both
	reference a report, 'Open Cases by Type and Reason', that does not exist
	anywhere in the system -- already non-functional. 'Total Closed Tickets in
	the Last 7 Days' is marked is_standard=1 but has no backing source file
	anywhere on disk -- a true orphan; Dashboard Chart isn't one of the
	doctypes bench migrate's own 'Removing orphan ...' cleanup pass covers, so
	this kind of orphan never gets auto-removed. Confirmed by the user to
	delete all three rather than investigate further. Idempotent."""

	for chart_name in BROKEN_CHARTS:
		if frappe.db.exists("Dashboard Chart", chart_name):
			frappe.delete_doc("Dashboard Chart", chart_name, ignore_permissions=True, force=True)
