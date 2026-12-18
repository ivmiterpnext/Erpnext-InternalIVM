import frappe
from frappe import _


@frappe.whitelist()
def override_project_dashboard(data):
	return {
		"heatmap": True,
		"heatmap_message": _("This is based on the Time Sheets created against this project"),
		"fieldname": "project",
		"non_standard_fieldnames": {"Warehouse Request": "related_project"},
		"transactions": [
			{
				"label": _("Project"),
				"items": ["Task", "Timesheet", "Issue", "Project Update"],
			},
			{"label": _("Material"), "items": ["Material Request", "BOM", "Stock Entry"]},
			{"label": _("Sales"), "items": ["Sales Order", "Delivery Note", "Sales Invoice"]},
			{"label": _("Purchase"), "items": ["Purchase Order", "Purchase Receipt", "Purchase Invoice"]},
			{"label": _("Warehouse Request"), "items": ["Warehouse Request"]},
			{"label": _("Claim"), "items": ["Expense Claim"]},
		],
	}
