# Copyright (c) 2026, korecent and contributors
# For license information, please see license.txt

from frappe.model.document import Document

from ivm.deployments.services import bins


class LockerBinTemplate(Document):
	def validate(self) -> None:
		self._auto_set_smartscreen_and_3d()
		self._validate_capacity()

	def _auto_set_smartscreen_and_3d(self) -> None:
		if self.equipment_type == "SmartVault":
			self.is_3d = 0
		if bins.implied_smartscreen(self.equipment_type, self.is_3d):
			self.smartscreen = 1

	def _validate_capacity(self) -> None:
		parsed = bins.parse_bins(self.bins_data)
		if not parsed:
			return
		profile = bins.profile_for_equipment(
			self.equipment_type,
			self.smartscreen,
			self.is_3d,
			self.get("column_count") or 1,
		)
		bins.validate_bins(parsed, profile, self.template_name)
