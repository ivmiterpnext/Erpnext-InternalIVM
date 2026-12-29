import frappe


def execute():
	"""Clean up Dashboard Chart Link rows left dangling by
	delete_broken_leads_dashboard_chart and delete_broken_it_dashboard_charts -- those
	patches deleted the Dashboard Chart docs themselves but never removed the Dashboard
	Chart Link rows on Dashboards (e.g. 'CRM') that still referenced them, so visiting an
	affected Dashboard throws DoesNotExistError. Covers any Dashboard, not just the ones
	those two patches happened to affect. Idempotent."""

	existing_charts = set(frappe.get_all("Dashboard Chart", pluck="name"))

	for dashboard_name in frappe.get_all("Dashboard", pluck="name"):
		dashboard = frappe.get_doc("Dashboard", dashboard_name)
		orphaned = [c for c in dashboard.charts if c.chart not in existing_charts]
		if not orphaned:
			continue
		dashboard.charts = [c for c in dashboard.charts if c.chart in existing_charts]
		dashboard.save(ignore_permissions=True)
