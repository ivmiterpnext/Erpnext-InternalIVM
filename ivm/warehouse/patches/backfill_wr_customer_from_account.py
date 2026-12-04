"""
Backfill the core 'customer' field on Warehouse Request from the legacy
'account' custom field, where 'customer' is empty and 'account' is set.

'account' is left in place untouched by this patch (it is not being retired
here). Rows where both fields are set to different values are deliberately
skipped and logged to the Error Log for manual review rather than
auto-resolved.

Safe to run repeatedly (idempotent): the UPDATE only touches rows where
'customer' is still empty, and the conflict check is read-only.
"""

import frappe


def execute():
	frappe.reload_doctype("Warehouse Request")

	frappe.db.sql(
		"""
		UPDATE `tabWarehouse Request`
		SET customer = account
		WHERE (customer IS NULL OR customer = '')
		  AND account IS NOT NULL AND account != ''
		"""
	)

	conflicts = frappe.db.sql(
		"""
		SELECT name, account, customer
		FROM `tabWarehouse Request`
		WHERE account IS NOT NULL AND account != ''
		  AND customer IS NOT NULL AND customer != ''
		  AND account != customer
		""",
		as_dict=True,
	)
	if conflicts:
		conflict_lines = "\n".join(
			f"  {row.name}: account={row.account!r}, customer={row.customer!r}" for row in conflicts
		)
		frappe.log_error(
			title="Warehouse Request account/customer conflicts need manual review",
			message=(
				"backfill_wr_customer_from_account patch found Warehouse Requests where "
				"account and customer are both set to different values. Neither field was "
				"modified for these rows -- review and fix manually.\n\n" + conflict_lines
			),
		)

	frappe.db.commit()
