"""
Renames the ``bin_type`` value "PWR" to "Control Panel" in bins_data JSON
on every SmartLocker, SmartSync, and SmartVault column row.

"PWR" only ever appears as a quoted bin_type value in this JSON (never as a
substring of bin_size or bin_number, which are always digit strings), so a
plain SQL REPLACE on the quoted literal is safe and avoids a per-row
JSON parse/re-serialize round trip. SmartVault is included defensively even
though no observed vault record uses bin_type "PWR" today — a no-op there.

Safe to re-run: each UPDATE only touches rows that still contain "PWR".
"""

import frappe

TABLES = (
	"tabDeployment SmartLocker Details",
	"tabDeployment SmartSync Details",
	"tabDeployment SmartVault Details",
)


def execute():
	for table in TABLES:
		count = frappe.db.sql(
			f"SELECT COUNT(*) FROM `{table}` WHERE bins_data LIKE %s",
			('%"PWR"%',),
		)[0][0]

		if not count:
			print(f"{table}: no bin_type 'PWR' rows found.")
			continue

		frappe.db.sql(
			f"""
			UPDATE `{table}`
			SET bins_data = REPLACE(bins_data, '"PWR"', '"Control Panel"')
			WHERE bins_data LIKE %s
			""",
			('%"PWR"%',),
		)
		print(f"{table}: rewrote bin_type 'PWR' -> 'Control Panel' on {count} row(s).")
