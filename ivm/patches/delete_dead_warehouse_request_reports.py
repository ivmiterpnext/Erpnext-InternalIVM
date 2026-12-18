import frappe

DEAD_REPORTS = [
	"All Warehouse Requests",
	"All WR by Becca and Daniel",
	"My Warehouse Requests",
	"Quarterly Metrics",
	"S&I Management All Warehouse Requests",
	"S&I Management New Requests",
	"S&I Management Open Cases",
	"S&I Monte",
	"S&I Sean Whitaker",
	"S&I Will Ott",
	"Warehouse 24 metrics",
	"Weekly Number Warehouse",
	"WR - Product Testing",
]


def execute():
	"""Delete 13 ad hoc, non-standard Warehouse Request reports reviewed and
	confirmed as cruft by the user. All were fixture-tracked (is_standard=No,
	captured generically via ivm/fixtures/report.json) rather than code-shipped,
	so this patch handles DB deletion; the corresponding blocks must also be
	removed from the fixture JSON source or they will resurrect on next
	migrate (fixture sync only adds/updates, never deletes). Idempotent."""

	for report_name in DEAD_REPORTS:
		if frappe.db.exists("Report", report_name):
			frappe.delete_doc("Report", report_name, ignore_permissions=True, force=True)
