# Copyright (c) 2023, korecent and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class ConnectivityType(Document):
	pass


@frappe.whitelist()
def get_connectivity_type_record(record_name):
	doc = frappe.get_doc("Connectivity Type", record_name)
	return doc.as_dict()
