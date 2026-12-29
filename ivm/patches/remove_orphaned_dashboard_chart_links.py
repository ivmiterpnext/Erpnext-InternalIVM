import frappe


def execute():
	"""Clean up Dashboard Chart Link rows left dangling by
	delete_broken_leads_dashboard_chart and delete_broken_it_dashboard_charts -- those
	patches deleted the Dashboard Chart docs themselves but never removed the Dashboard
	Chart Link rows on Dashboards (e.g. 'CRM') that still referenced them, so visiting an
	affected Dashboard throws DoesNotExistError. Covers any Dashboard, not just the ones
	those two patches happened to affect.

	Deletes the child rows directly via frappe.db.delete rather than loading the parent
	Dashboard and calling save() -- Dashboard.validate() blocks saves on standard
	dashboards (is_standard=1) unless frappe.conf.developer_mode is set, which production
	never has. Idempotent."""

	existing_charts = set(frappe.get_all("Dashboard Chart", pluck="name"))

	orphaned_links = [
		link.name
		for link in frappe.get_all("Dashboard Chart Link", fields=["name", "chart"])
		if link.chart not in existing_charts
	]
	if orphaned_links:
		frappe.db.delete("Dashboard Chart Link", {"name": ["in", orphaned_links]})
