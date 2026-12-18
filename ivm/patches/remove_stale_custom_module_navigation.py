import frappe

STALE_CUSTOM_MODULES = ("IT (Custom)", "Deployments (Custom)")
IVM_DOCK_SIDEBARS = ("Deployments", "IT", "Warehousing", "Vending Management")
MODULE_REFERENCING_DOCTYPES = ("Workspace", "Sidebar", "DocType", "Report")


def execute():
	ivm_dock = frappe.db.get_value("Dock", {"app": "ivm", "user": "", "standard": 0}, "name")
	if ivm_dock:
		other_site_docks = frappe.get_all(
			"Dock", filters={"user": "", "name": ["!=", ivm_dock]}, pluck="name"
		)
		if other_site_docks:
			frappe.db.delete(
				"Dock Item",
				{
					"parenttype": "Dock",
					"parent": ["in", other_site_docks],
					"link_type": "Sidebar",
					"link_to": ["in", [*IVM_DOCK_SIDEBARS, *STALE_CUSTOM_MODULES]],
				},
			)

	for module in STALE_CUSTOM_MODULES:
		frappe.db.delete("Dock Item", {"link_type": "Sidebar", "link_to": module})
		if frappe.db.exists("Sidebar", module):
			frappe.delete_doc("Sidebar", module, ignore_permissions=True, force=True)
		if frappe.db.get_value("Module Def", module, "custom") and not _module_in_use(module):
			frappe.delete_doc("Module Def", module, ignore_permissions=True, force=True)


def _module_in_use(module):
	return any(frappe.db.exists(doctype, {"module": module}) for doctype in MODULE_REFERENCING_DOCTYPES)
