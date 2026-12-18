import frappe


@frappe.whitelist()
def get_child_tasks(parent_task):
	if parent_task != "":
		return [frappe.db.get_list("Task", filters={"parent_task": parent_task}, fields=["name", "subject"])]
