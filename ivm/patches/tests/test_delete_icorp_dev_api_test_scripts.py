"""Tests for ivm.patches.delete_icorp_dev_api_test_scripts."""

import frappe
from frappe.tests import IntegrationTestCase

from ivm.patches import delete_icorp_dev_api_test_scripts as patch_module

UNRELATED_PROVIDER = "Unrelated Provider Test"


def _insert_leaked_fixtures() -> str:
	patch_module.execute()
	frappe.get_doc(
		{
			"doctype": "Server Script",
			"name": patch_module.LEAKED_CREDENTIAL_SERVER_SCRIPT,
			"script_type": "API",
			"api_method": patch_module.LEAKED_CREDENTIAL_SERVER_SCRIPT,
			"script": "pass",
		}
	).insert(ignore_permissions=True)
	frappe.get_doc(
		{
			"doctype": "Client Script",
			"name": patch_module.LEAKED_CREDENTIAL_CLIENT_SCRIPT,
			"dt": "Item",
			"script": "",
			"enabled": 0,
		}
	).insert(ignore_permissions=True)
	dev_app = frappe.get_doc(
		{"doctype": "Connected App", "provider_name": patch_module.DEV_ICORP_CONNECTED_APP_PROVIDER}
	).insert(ignore_permissions=True)
	frappe.get_doc({"doctype": "Token Cache", "connected_app": dev_app.name, "user": "Administrator"}).insert(
		ignore_permissions=True
	)
	return dev_app.name


class TestDeleteIcorpDevApiTestScripts(IntegrationTestCase):
	def test_deletes_leaked_scripts_and_dev_connected_app(self):
		dev_app_name = _insert_leaked_fixtures()
		unrelated_app = frappe.get_doc(
			{"doctype": "Connected App", "provider_name": UNRELATED_PROVIDER}
		).insert(ignore_permissions=True)

		patch_module.execute()

		self.assertFalse(frappe.db.exists("Server Script", patch_module.LEAKED_CREDENTIAL_SERVER_SCRIPT))
		self.assertFalse(frappe.db.exists("Client Script", patch_module.LEAKED_CREDENTIAL_CLIENT_SCRIPT))
		self.assertFalse(frappe.db.exists("Connected App", dev_app_name))
		self.assertFalse(frappe.db.exists("Token Cache", {"connected_app": dev_app_name}))
		self.assertTrue(frappe.db.exists("Connected App", unrelated_app.name))

	def test_is_idempotent_when_nothing_exists(self):
		patch_module.execute()
		patch_module.execute()

		self.assertFalse(frappe.db.exists("Server Script", patch_module.LEAKED_CREDENTIAL_SERVER_SCRIPT))
