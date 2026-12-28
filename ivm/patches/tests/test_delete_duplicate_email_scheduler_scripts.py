"""Tests for ivm.patches.delete_duplicate_email_scheduler_scripts."""

import frappe
from frappe.tests import IntegrationTestCase

from ivm.patches import delete_duplicate_email_scheduler_scripts as patch_module

UNRELATED_SCRIPT = "Unrelated Scheduler Script Test"


def _insert_scheduler_script(name: str) -> None:
	if frappe.db.exists("Server Script", name):
		return
	frappe.get_doc(
		{
			"doctype": "Server Script",
			"name": name,
			"script_type": "Scheduler Event",
			"event_frequency": "Cron",
			"cron_format": "*/2 * * * *",
			"disabled": 0,
			"script": "pass",
		}
	).insert(ignore_permissions=True)


def _scheduled_job_names(script_name: str) -> list[str]:
	return frappe.get_all("Scheduled Job Type", filters={"server_script": script_name}, pluck="name")


class TestDeleteDuplicateEmailSchedulerScripts(IntegrationTestCase):
	def test_deletes_duplicate_scripts_and_stops_their_scheduled_jobs(self):
		for script_name in patch_module.DUPLICATE_SCHEDULER_SCRIPTS:
			_insert_scheduler_script(script_name)
		job_names = {
			script_name: _scheduled_job_names(script_name)
			for script_name in patch_module.DUPLICATE_SCHEDULER_SCRIPTS
		}
		self.assertTrue(all(job_names.values()))

		patch_module.execute()

		for script_name in patch_module.DUPLICATE_SCHEDULER_SCRIPTS:
			self.assertFalse(frappe.db.exists("Server Script", script_name))
			for job_name in job_names[script_name]:
				self.assertTrue(frappe.db.get_value("Scheduled Job Type", job_name, "stopped"))

	def test_leaves_unrelated_scripts_untouched(self):
		_insert_scheduler_script(UNRELATED_SCRIPT)

		patch_module.execute()

		self.assertTrue(frappe.db.exists("Server Script", UNRELATED_SCRIPT))

	def test_is_idempotent_when_nothing_exists(self):
		patch_module.execute()
		patch_module.execute()

		for script_name in patch_module.DUPLICATE_SCHEDULER_SCRIPTS:
			self.assertFalse(frappe.db.exists("Server Script", script_name))
