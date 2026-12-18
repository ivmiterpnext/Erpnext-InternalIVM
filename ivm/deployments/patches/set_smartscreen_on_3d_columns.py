"""
Sets smartscreen=1 on every SmartLocker/SmartSync row where 3d_printed=1
and smartscreen=0, now that 3D columns always imply SmartScreen (the 12"
control panel rule only applies to SmartScreen variants). No-op on
dev.local/test.local today (no such rows exist there), this covers prod.

Deliberately does NOT touch SmartVault rows with smartscreen=0 (2 exist in
dev.local today, both with no bins) — per product decision, vault rows are
only corrected the next time they're actually saved through the normal
validate() path, not backfilled here.
"""

import frappe

TABLES = ("tabDeployment SmartLocker Details", "tabDeployment SmartSync Details")


def execute():
	for table in TABLES:
		count = frappe.db.sql(f"SELECT COUNT(*) FROM `{table}` WHERE `3d_printed` = 1 AND smartscreen = 0")[
			0
		][0]
		if not count:
			print(f"{table}: no 3D rows with smartscreen=0 found.")
			continue
		frappe.db.sql(f"UPDATE `{table}` SET smartscreen = 1 WHERE `3d_printed` = 1 AND smartscreen = 0")
		print(f"{table}: set smartscreen=1 on {count} 3D row(s).")
