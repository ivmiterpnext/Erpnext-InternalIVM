import frappe
from frappe.utils import add_days, now_datetime

SWAP_TABLES = ("tabVersion", "tabCommunication", "tabData Import Log")
ALLOWED_SITES = ("dev.local", "test.local")
BATCH_SIZE = 20000


def run(days: int) -> dict:
	_guard()
	cutoff = add_days(now_datetime(), -days)

	result = {"cutoff": str(cutoff)}
	for table in SWAP_TABLES:
		_drop_leftovers(table)
	for table in SWAP_TABLES:
		result[table] = _copy_swap(table, cutoff)

	result["orphan_comm_links_deleted"] = _delete_in_batches(
		f"DELETE FROM `tabCommunication Link` WHERE parent NOT IN (SELECT name FROM `tabCommunication`) LIMIT {BATCH_SIZE}"
	)
	result["orphan_files_deleted"] = _delete_in_batches(
		f"DELETE FROM `tabFile` WHERE attached_to_doctype = 'Communication' "
		f"AND attached_to_name NOT IN (SELECT name FROM `tabCommunication`) LIMIT {BATCH_SIZE}"
	)

	frappe.db.sql(
		"ANALYZE TABLE `tabVersion`, `tabCommunication`, `tabData Import Log`, "
		"`tabCommunication Link`, `tabFile`"
	)
	return result


def _guard():
	if frappe.local.site not in ALLOWED_SITES or not frappe.conf.get("mute_emails"):
		frappe.throw(
			f"prune_history refuses to run on {frappe.local.site!r}: "
			"only dev.local/test.local with mute_emails set"
		)


def _drop_leftovers(table):
	frappe.db.sql_ddl(f"DROP TABLE IF EXISTS `{table}__keep`")
	frappe.db.sql_ddl(f"DROP TABLE IF EXISTS `{table}__old`")


def _copy_swap(table, cutoff):
	keep, old = f"{table}__keep", f"{table}__old"

	frappe.db.sql_ddl(f"CREATE TABLE `{keep}` LIKE `{table}`")
	frappe.db.sql(
		f"INSERT INTO `{keep}` SELECT * FROM `{table}` WHERE creation >= %(cutoff)s",
		{"cutoff": cutoff},
	)
	frappe.db.commit()
	frappe.db.sql_ddl(f"RENAME TABLE `{table}` TO `{old}`, `{keep}` TO `{table}`")

	# Rows written between the snapshot INSERT and the RENAME landed in the old table only.
	frappe.db.sql(
		f"INSERT IGNORE INTO `{table}` SELECT * FROM `{old}` WHERE creation >= %(cutoff)s",
		{"cutoff": cutoff},
	)
	frappe.db.commit()

	before_mb = _size_mb(old)
	rows_kept = _count(table)
	after_mb = _size_mb(table)
	frappe.db.sql_ddl(f"DROP TABLE `{old}`")

	return {"before_mb": before_mb, "after_mb": after_mb, "rows_kept": rows_kept}


def _delete_in_batches(statement):
	total = 0
	while True:
		frappe.db.sql(statement)
		affected = frappe.db.sql("SELECT ROW_COUNT()")[0][0]
		frappe.db.commit()
		total += affected
		if not affected:
			return total


def _size_mb(table):
	row = frappe.db.sql(
		"SELECT ROUND((data_length + index_length) / 1048576, 1) FROM information_schema.tables "
		"WHERE table_schema = DATABASE() AND table_name = %s",
		(table,),
	)
	return float(row[0][0]) if row else None


def _count(table):
	return frappe.db.sql(f"SELECT COUNT(*) FROM `{table}`")[0][0]
