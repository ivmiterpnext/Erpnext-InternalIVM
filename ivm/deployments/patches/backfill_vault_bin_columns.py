"""
Backfills a "column" (1-based, matching bins.VAULT_COLUMNS of 48" each) onto
every bin in existing SmartVault bins_data, which predates the per-bin
column field. Columns are inferred by walking each row's bins in order and
starting a new column once the running total would exceed 48" — confirmed
against every vault record in dev.local before this patch was written: zero
bins fail to divide evenly into clean 48" columns, including every full
240" vault (mixed 4"/8" sizes included), so this is a safe, lossless
backfill rather than a guess.

Must run BEFORE any bin validation logic that assumes vault bins have an
explicit column (see ivm.deals.doctype.deployment_location's
_enforce_column_rows and ivm.deployments.event_handlers.project's
_enforce_column_rows, both of which loop over smartvault_details as of the
change that accompanies this patch) — once that validation is live, an
un-backfilled 240" vault would otherwise collapse into a single over-height
column 1 and fail to save.

Rows that don't divide evenly into 48" columns (a bin would straddle a
boundary) are logged via frappe.log_error and left untouched rather than
guessed at.
"""

import json

import frappe

COLUMN_HEIGHT = 48
DOCTYPES = ("Deployment SmartVault Details",)


def execute():
	for table in DOCTYPES:
		rows = frappe.db.sql(
			f"SELECT name, bins_data FROM `tab{table}` WHERE bins_data LIKE '[{{%'",
			as_dict=True,
		)
		updated = 0
		skipped = 0
		for row in rows:
			try:
				bins = json.loads(row.bins_data)
			except (TypeError, ValueError):
				continue
			if any("column" in b for b in bins):
				continue  # already backfilled or authored with columns

			columned, clean = _assign_columns(bins)
			if not clean:
				frappe.log_error(
					title="Vault column backfill: ambiguous layout",
					message=f'{table} {row.name}: a bin straddles a 48" column boundary, left untouched.',
				)
				skipped += 1
				continue

			frappe.db.set_value(table, row.name, "bins_data", json.dumps(columned), update_modified=False)
			updated += 1

		print(f"{table}: backfilled {updated} row(s), skipped {skipped} ambiguous row(s).")


def _assign_columns(bins: list[dict]) -> tuple[list[dict], bool]:
	"""Return (bins_with_column, clean) — clean is False if any bin straddled a boundary."""
	result = []
	col = 1
	col_total = 0
	clean = True

	for b in bins:
		try:
			size = int(b.get("bin_size") or 0)
		except (TypeError, ValueError):
			size = 0

		if col_total + size > COLUMN_HEIGHT:
			clean = False
			col += 1
			col_total = 0

		b = dict(b)
		b["column"] = col
		result.append(b)
		col_total += size

		if col_total == COLUMN_HEIGHT:
			col += 1
			col_total = 0

	return result, clean
