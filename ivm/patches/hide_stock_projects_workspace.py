import frappe


def execute():
	"""Hide the stock 'Projects' workspace now that 'Deployments' (ivm-owned)
	covers the same Project/Task/Timesheet surface for this domain. Only
	touches the record if it is still core/standard-owned and currently
	visible — never fixture-tracked, since Workspace.standard=1 means it's
	erpnext's, not ivm's, to own."""
	if not frappe.db.exists("Workspace", "Projects"):
		return
	if not frappe.db.get_value("Workspace", "Projects", "standard"):
		return
	if frappe.db.get_value("Workspace", "Projects", "is_hidden"):
		return
	frappe.db.set_value("Workspace", "Projects", "is_hidden", 1)
