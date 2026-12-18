import frappe

DOCTYPES_TO_DROP = [
	"Computer Module List",
	"Computer Interface Module",
	"Calendar Events",
	"Site Visit",
	"Warehouse Employee List",
	"Warehouse Employees",
]


def execute():
	"""Remove a batch of abandoned/dead ivm doctypes and their data, identified during
	investigation of unexpected shortcuts appearing on the new IVM Home workspace:

	- Computer Interface Module / Computer Module List: a CIM hardware master list and
	  its Table wrapper. Zero usage on Warehouse Request (the field existed but was never
	  populated in 11,313 records); only lightly used on Opportunity (12 rows / 9 records)
	  via a Custom Field, which is also being removed.
	- Calendar Events: Korecent-authored scaffolding, 1 test record ever created, its
	  hooks.py JS bundle entry pointed at a file that doesn't exist, empty controller.
	- Site Visit: another Korecent-authored stub, 196 records all created in a single
	  13-minute batch in 2023 and never touched since, zero DocField references anywhere.
	- Warehouse Employee List / Warehouse Employees: orphaned bonus-tracking data --
	  confirmed abandoned by the user. Warehouse Employee List's 230 rows all carry
	  parenttype=Warehouse Request, parentfield=bonus_requirement_met, a field that no
	  longer exists on that DocType (removed previously; see
	  ivm.warehouse.patches.drop_wr_dead_custom_fields's docstring, which documents this
	  same field and believed its sole writer -- the "Warehouse Bonus Time Stamp" Client
	  Script -- had already been deleted; it had not, and is removed here too.

	Deleting a DocType record does not drop its SQL table (Frappe has no automatic
	table-removal on doc deletion), so this explicitly drops each one with raw DDL after
	the DocType and its Custom Field reference are deleted. Order matters: the Opportunity
	Custom Field referencing 'Computer Module List' as its options must be deleted before
	'Computer Module List' itself, or DocType deletion will refuse (still-referenced
	options). Warehouse Request's own reference to 'Computer Module List' needs no action
	here -- it was a native JSON field, already removed from the DocType source, and
	reconciled by this migrate's own schema sync before this patch (a post_model_sync
	patch) runs.

	Idempotent -- every step is existence-guarded and safe to run repeatedly."""

	if frappe.db.exists("Custom Field", "Opportunity-computer_interface_modules_availablee"):
		frappe.delete_doc(
			"Custom Field",
			"Opportunity-computer_interface_modules_availablee",
			ignore_permissions=True,
			force=True,
		)

	if frappe.db.exists("Client Script", "Warehouse Bonus Time Stamp"):
		frappe.delete_doc("Client Script", "Warehouse Bonus Time Stamp", ignore_permissions=True, force=True)

	for doctype in DOCTYPES_TO_DROP:
		if frappe.db.exists("DocType", doctype):
			frappe.delete_doc("DocType", doctype, ignore_permissions=True, force=True)

	frappe.db.commit()

	for doctype in DOCTYPES_TO_DROP:
		table_name = f"tab{doctype}"
		frappe.db.sql_ddl(f"DROP TABLE IF EXISTS `{table_name}`")

	if frappe.db.exists("Workspace", "IVM Home"):
		if not frappe.db.get_value("Workspace", "IVM Home", "hide_custom"):
			frappe.db.set_value("Workspace", "IVM Home", "hide_custom", 1)
