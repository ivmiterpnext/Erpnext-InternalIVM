import frappe

COMPANY = "IVM"
STAGING_WAREHOUSES = {
	"Ready to Ship": "All Warehouses - I",
	"Ready for Technician": "IT - I",
}


def execute():
	if not frappe.db.exists("Company", COMPANY):
		return

	for warehouse_name, parent_warehouse in STAGING_WAREHOUSES.items():
		if not frappe.db.exists("Warehouse", parent_warehouse):
			continue
		if frappe.db.exists("Warehouse", {"warehouse_name": warehouse_name, "company": COMPANY}):
			continue
		frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": warehouse_name,
				"parent_warehouse": parent_warehouse,
				"company": COMPANY,
			}
		).insert(ignore_permissions=True)
