# Copyright (c) 2026, korecent and Contributors
# See license.txt

import json

import frappe
from frappe.tests.utils import FrappeTestCase


def _ensure_bin_sizes(*sizes):
	for size in sizes:
		if frappe.db.exists("Bin Size", size):
			frappe.db.set_value("Bin Size", size, "enabled", 1)
		else:
			frappe.get_doc({"doctype": "Bin Size", "bin_size": size, "enabled": 1}).insert(
				ignore_permissions=True
			)


def _template(**kwargs):
	defaults = {
		"doctype": "Locker Bin Template",
		"template_name": frappe.generate_hash(length=10),
		"equipment_type": "SmartLocker",
		"bins_data": "[]",
	}
	defaults.update(kwargs)
	return frappe.get_doc(defaults)


class TestLockerBinTemplate(FrappeTestCase):
	def setUp(self):
		_ensure_bin_sizes("4", "8", "12", "16", "20", "24")

	def test_3d_forces_smartscreen_on(self):
		doc = _template(is_3d=1, smartscreen=0)
		doc.insert(ignore_permissions=True)
		self.assertEqual(doc.smartscreen, 1)

	def test_smartvault_forces_is_3d_off_and_smartscreen_on(self):
		doc = _template(equipment_type="SmartVault", is_3d=1, smartscreen=0)
		doc.insert(ignore_permissions=True)
		self.assertEqual(doc.is_3d, 0)
		self.assertEqual(doc.smartscreen, 1)

	def test_standard_smartlocker_leaves_flags_untouched(self):
		doc = _template(is_3d=0, smartscreen=0)
		doc.insert(ignore_permissions=True)
		self.assertEqual(doc.is_3d, 0)
		self.assertEqual(doc.smartscreen, 0)

	def test_empty_bins_data_passes(self):
		doc = _template(bins_data="[]")
		doc.insert(ignore_permissions=True)

	def test_capacity_within_height_passes(self):
		bins = [{"bin_type": "Storage", "bin_size": "24", "bin_number": "1"}] * 2 + [
			{"bin_type": "Storage", "bin_size": "20", "bin_number": "3"}
		]
		doc = _template(bins_data=json.dumps(bins))
		doc.insert(ignore_permissions=True)

	def test_capacity_over_height_raises(self):
		bins = [{"bin_type": "Storage", "bin_size": "24", "bin_number": str(i)} for i in range(4)]
		doc = _template(bins_data=json.dumps(bins))
		with self.assertRaises(frappe.ValidationError):
			doc.insert(ignore_permissions=True)

	def test_smartvault_disallowed_bin_size_raises(self):
		bins = [{"bin_type": "Storage", "bin_size": "16", "bin_number": "1"}]
		doc = _template(equipment_type="SmartVault", bins_data=json.dumps(bins))
		with self.assertRaises(frappe.ValidationError):
			doc.insert(ignore_permissions=True)
