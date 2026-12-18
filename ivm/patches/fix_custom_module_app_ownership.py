import frappe

ORPHANED_CUSTOM_MODULES = ["IT", "Warehousing", "Vending Management"]


def execute():
	"""Correct app ownership for ivm's own custom modules that were left pointing at
	'erpnext' instead of 'ivm'. These are site-created custom Module Def records (no
	folder in any app, custom=1) whose app_name is purely a placement hint -- but
	landing on 'erpnext' makes Desk treat them as an ERPNext module, switching the
	whole app context away from ivm the moment you click into one. Same root cause
	already fixed for 'Deployments (Custom)' earlier; these three were missed because
	they're pinned onto ivm's dock, not Workspace.module, which is a separate field.

	Idempotent -- only touches records still pointing at erpnext."""

	for module in ORPHANED_CUSTOM_MODULES:
		if not frappe.db.exists("Module Def", module):
			continue
		doc = frappe.db.get_value("Module Def", module, ["app_name", "custom"], as_dict=True)
		if doc.custom and doc.app_name == "erpnext":
			frappe.db.set_value("Module Def", module, "app_name", "ivm")
