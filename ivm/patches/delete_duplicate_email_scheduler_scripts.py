import frappe

DUPLICATE_SCHEDULER_SCRIPTS = (
	"Pull Emails Every 2 Minutes",
	"Send Emails Every 2 Minutes",
	"Send Notifications Every 2 Mins",
)


def execute():
	for script_name in DUPLICATE_SCHEDULER_SCRIPTS:
		if frappe.db.exists("Server Script", script_name):
			frappe.delete_doc("Server Script", script_name, ignore_permissions=True, force=True)
