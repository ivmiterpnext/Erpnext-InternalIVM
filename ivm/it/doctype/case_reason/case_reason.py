# Copyright (c) 2023, korecent and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class CaseReason(Document):
	pass


@frappe.whitelist()
def get_case_sub_reason_options(case_reason):
	if case_reason == "":
		return []
	doc = frappe.get_doc("Case Reason", case_reason)
	child_table_records = doc.get("case_sub_reason")
	child_field_values = [child_record.get("case_sub_reason") for child_record in child_table_records]
	return child_field_values
