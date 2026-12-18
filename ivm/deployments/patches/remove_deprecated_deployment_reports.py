import frappe

REPORTS_TO_DELETE = [
	"Active Deployments",
	"Deployment Cases Closed This FY",
	"Last Activity on Deployments",
	"All Open Active Deployments",
	"Deployment test",
	"Deployments 24",
	"Deployments with Ship Date",
	"My Open Deployments",
	"QuarterlyMetricsDeployments",
	"Tim's Address Report for Deployments",
	"Weekly Numbers Deployments",
	'Becca\'s "Build / Shipping / Install" Queue',
	'Becca\'s "Pre-Build" Queue',
	"Monthly Machine Management Report",
	"Nathan's New Report",
	"Shipping Information Report for Logistics",
	"Weekly Equipment Count",
]


def execute():
	"""Delete every deployment-related Report except 'All open deployments dashboard' (idempotent)."""
	for name in REPORTS_TO_DELETE:
		if frappe.db.exists("Report", name):
			frappe.delete_doc("Report", name, ignore_permissions=True, force=True)

	# "Deployment Cases Closed This FY" is also manually linked into the stock
	# Frappe CRM app's "CRM" Dashboard (Dashboard Chart Link child row). That
	# link is pure DB state, not sourced from any file, so it must be removed
	# explicitly or it dangles once the chart itself is gone.
	frappe.db.delete(
		"Dashboard Chart Link",
		{"parenttype": "Dashboard", "parentfield": "charts", "chart": "Deployment Cases Closed This FY"},
	)

	if frappe.db.exists("Dashboard Chart", "Deployment Cases Closed This FY"):
		frappe.delete_doc(
			"Dashboard Chart", "Deployment Cases Closed This FY", ignore_permissions=True, force=True
		)
