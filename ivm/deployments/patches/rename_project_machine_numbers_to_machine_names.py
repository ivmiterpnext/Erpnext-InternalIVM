"""
Rename Project.machine_numbers to Project.machine_names.

frappe.model.utils.rename_field.rename_field() requires the new field to
already exist in the doctype's meta, but patches always run before
sync_customizations() in any given migrate (pre_model_sync/post_model_sync
patches -> sync_all() -> sync_fixtures() -> sync_customizations(), per
frappe/migrate.py's MigrateManager) -- so the machine_names Custom Field
declared in ivm/ivm/custom/project.json wouldn't exist yet if this patch
only relied on that file being synced. Rather than requiring two separate
migrate passes (create the field in one, rename in the next -- the pattern
used by ivm.deployments.patches.drop_project_custom_master_customer), this
patch creates the Custom Field itself first, matching project.json's
declaration exactly, so the whole rename completes in a single migrate.
sync_customizations() re-processing the same (already-matching) declaration
afterward in the same migrate is a no-op, not a conflict.

rename_field() copies Project.machine_numbers values into Project.machine_names,
and updates:
  - Property Setters referencing the old field_name
  - other Custom Fields' insert_after pointing at the old fieldname
  - Report Builder reports' stored filters/columns/sort (e.g. "All open
    deployments dashboard")
  - legacy per-user list-column settings (tabDefaultValue "_list_settings:%")

It does NOT delete the old Custom Field or drop the old DB column -- Frappe
never does either automatically (see the pattern used throughout this app's
other drop_*_column patches). This patch does both explicitly, safe to re-run.
"""

import frappe
from frappe.model.utils.rename_field import rename_field


def execute():
	if not frappe.db.exists("Custom Field", "Project-machine_names"):
		frappe.get_doc(
			{
				"doctype": "Custom Field",
				"dt": "Project",
				"fieldname": "machine_names",
				"label": "Machine Names",
				"fieldtype": "Data",
				"insert_after": "custom_machine_numbers_section",
				"in_list_view": 1,
				"in_global_search": 1,
				"translatable": 1,
				"module": "IVM",
			}
		).insert(ignore_permissions=True)

	if frappe.db.has_column("Project", "machine_numbers") and frappe.db.has_column(
		"Project", "machine_names"
	):
		rename_field("Project", "machine_numbers", "machine_names")

	if frappe.db.exists("Custom Field", "Project-machine_numbers"):
		frappe.delete_doc("Custom Field", "Project-machine_numbers", ignore_permissions=True, force=True)

	if frappe.db.has_column("Project", "machine_numbers"):
		frappe.db.sql_ddl("ALTER TABLE `tabProject` DROP COLUMN `machine_numbers`")
